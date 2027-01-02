from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from http import HTTPStatus
import json
from typing import Protocol
import uuid

from googleapiclient.errors import HttpError
from httplib2 import Response
from pydantic import RootModel
import pytest

from app.drive.google_schemas import GooglePermission
from app.drive.retry import ProviderDeadlineError
from app.files.errors import DriveUpstreamError
from app.identifiers import DriveId, DrivePermissionId, FileId, GoogleUserId, UserId
from app.models.user import User
from app.pages.drive import GooglePageStore, PageStore
from app.pages.errors import (
    PageAudienceIncompleteError,
    PageAudienceNotAppliedError,
    PageNotFoundError,
    PageSharingChangedError,
    PageSharingRejectedError,
    PageSharingUnmanagedError,
)
from app.pages.schemas import (
    InviteeKind,
    NamedAudience,
    NewGrant,
    OnlyMeAudience,
    OrganizationAudience,
    OutsideAudience,
    PageAccess,
    PageDetails,
    PageMember,
    PageOwner,
    PageRole,
    PageSharing,
    PersonOrGroupAccess,
    RoleChange,
    SharingChanges,
)
from tests.support import dependency


_PAGE = FileId("reserved-1")
_GOOGLE_BATCH_LIMIT = 100


class _AppProperties(RootModel[dict[str, str]], frozen=True): ...


class _Media(Protocol):
    def size(self) -> int: ...

    def getbytes(self, begin: int, length: int) -> bytes: ...


def _permission(identifier: str, body: Mapping[str, object]) -> GooglePermission:
    return GooglePermission.model_validate({"id": identifier, **body})


_OWNER = _permission("owner", {"type": "user", "role": "owner", "emailAddress": "owner@sarj.ai"})


@dataclass(frozen=True)
class _StoredFile:
    name: str
    content: bytes = b""
    app_properties: Mapping[str, str] = field(default_factory=dict[str, str])
    permissions: tuple[GooglePermission, ...] | None = (_OWNER,)
    drive_id: DriveId | None = None
    owned_by_me: bool = True
    trashed: bool = False

    def reply(self, file_id: FileId) -> Mapping[str, object]:
        reply: Mapping[str, object] = {
            "id": file_id,
            "name": self.name,
            "mimeType": "text/html",
            "appProperties": self.app_properties,
            "driveId": self.drive_id,
            "ownedByMe": self.owned_by_me and self.drive_id is None,
            "trashed": self.trashed,
        }
        if self.permissions is None:
            return reply
        return {
            **reply,
            "permissions": [item.model_dump(by_alias=True) for item in self.permissions],
        }


def _denied(status: HTTPStatus, reason: str = "other") -> HttpError:
    content = {"error": {"errors": [{"reason": reason}]}}
    return HttpError(
        Response({"status": str(status.value), "retry-after": "0"}), json.dumps(content).encode()
    )


@dataclass(frozen=True)
class _Call:
    run: Callable[[], object]

    def execute(self) -> object:
        return self.run()


class _FakeGoogle:
    def __init__(self) -> None:
        self.stored: dict[FileId, _StoredFile] = {}
        self.sharing_requests: list[Mapping[str, object]] = []
        self.sharing_failures: Mapping[str, Exception] = {}
        self.removal_failure: Exception | None = None
        self.ignores_removals = False
        self.read_failure: Exception | None = None
        self.failing_reads: int | None = None
        self.opens_new_files_to_domain = False
        self.group_addresses: set[str] = set()

    def files(self) -> _FakeFiles:
        return _FakeFiles(self)

    def permissions(self) -> _FakePermissions:
        return _FakePermissions(self)

    def new_batch_http_request(
        self, callback: Callable[[str, object, HttpError | None], None]
    ) -> _FakeBatch:
        return _FakeBatch(callback)

    def share(self, file_id: FileId, body: Mapping[str, object]) -> None:
        current = self.stored[file_id].permissions or ()
        self.set_permissions(file_id, (*current, _permission(f"p{len(current)}", body)))

    def set_permissions(
        self, file_id: FileId, permissions: tuple[GooglePermission, ...] | None
    ) -> None:
        self.stored[file_id] = replace(self.stored[file_id], permissions=permissions)


@dataclass
class _FakeBatch:
    callback: Callable[[str, object, HttpError | None], None]
    calls: dict[str, _Call] = field(default_factory=dict)

    def add(self, call: _Call, *, request_id: str) -> None:
        self.calls[request_id] = call

    def execute(self) -> None:
        assert len(self.calls) <= _GOOGLE_BATCH_LIMIT
        for request_id, call in self.calls.items():
            try:
                reply = call.execute()
            except HttpError as error:
                self.callback(request_id, None, error)
            else:
                self.callback(request_id, reply, None)


@dataclass(frozen=True)
class _FakeFiles:
    google: _FakeGoogle

    def __getattr__(self, name: str) -> Callable[..., _Call]:
        assert name == "generateIds"
        return self._generate_ids

    @staticmethod
    def _generate_ids(**_: str | int) -> _Call:
        return _Call(lambda: {"ids": [_PAGE]})

    def create(
        self, *, body: Mapping[str, object], media_body: _Media, **options: str | bool
    ) -> _Call:
        def run() -> object:
            file_id = FileId(str(body["id"]))
            if file_id in self.google.stored:
                raise _denied(HTTPStatus.CONFLICT)
            self.google.stored[file_id] = _StoredFile(
                name=str(body["name"]),
                content=media_body.getbytes(0, media_body.size()),
                app_properties=_AppProperties.model_validate(body["appProperties"]).root,
            )
            if self.google.opens_new_files_to_domain and not options.get("ignoreDefaultVisibility"):
                self.google.share(file_id, {"type": "domain", "role": "reader"})
            return self.google.stored[file_id].reply(file_id)

        return _Call(run)

    def update(
        self,
        *,
        body: Mapping[str, object],
        media_body: _Media | None = None,
        **options: str | bool,
    ) -> _Call:
        def run() -> object:
            file_id = FileId(str(options["fileId"]))
            current = self.google.stored[file_id]
            self.google.stored[file_id] = replace(
                current,
                name=str(body.get("name", current.name)),
                trashed=bool(body.get("trashed", current.trashed)),
                content=(
                    current.content
                    if media_body is None
                    else media_body.getbytes(0, media_body.size())
                ),
            )
            return self.google.stored[file_id].reply(file_id)

        return _Call(run)

    def get(self, **options: str | bool) -> _Call:
        def run() -> object:
            file_id = FileId(str(options["fileId"]))
            if self.google.read_failure is not None and self.google.failing_reads != 0:
                if self.google.failing_reads is not None:
                    self.google.failing_reads -= 1
                raise self.google.read_failure
            if file_id not in self.google.stored:
                raise _denied(HTTPStatus.NOT_FOUND)
            return self.google.stored[file_id].reply(file_id)

        return _Call(run)


@dataclass(frozen=True)
class _FakePermissions:
    google: _FakeGoogle

    def create(self, *, body: Mapping[str, object], **options: str | bool) -> _Call:
        def run() -> object:
            self.google.sharing_requests.append({**body, **options})
            self._raise_configured_failure(str(body.get("emailAddress")))
            is_group = body.get("emailAddress") in self.google.group_addresses
            self.google.share(
                FileId(str(options["fileId"])), {**body, "type": "group"} if is_group else body
            )
            return {}

        return _Call(run)

    def update(self, *, body: Mapping[str, object], **options: str | bool) -> _Call:
        def run() -> object:
            file_id = FileId(str(options["fileId"]))
            current = self.google.stored[file_id].permissions or ()
            for item in current:
                if item.id == options["permissionId"]:
                    self._raise_configured_failure(str(item.email_address))
            self.google.set_permissions(
                file_id,
                tuple(
                    item.model_copy(update={"role": body["role"]})
                    if item.id == options["permissionId"]
                    else item
                    for item in current
                ),
            )
            return {}

        return _Call(run)

    def delete(self, **options: str | bool) -> _Call:
        def run() -> object:
            if self.google.removal_failure is not None:
                raise self.google.removal_failure
            if self.google.ignores_removals:
                return ""
            file_id = FileId(str(options["fileId"]))
            self.google.set_permissions(
                file_id,
                tuple(
                    item
                    for item in self.google.stored[file_id].permissions or ()
                    if item.id != options["permissionId"]
                ),
            )
            return ""

        return _Call(run)

    def _raise_configured_failure(self, address: str) -> None:
        if (failure := self.google.sharing_failures.get(address)) is not None:
            raise failure


class _NoRefresh:
    google_refresh_handler = None


@pytest.fixture
def google() -> _FakeGoogle:
    return _FakeGoogle()


@pytest.fixture
def store(google: _FakeGoogle) -> PageStore:
    user = User()
    user.id = UserId(uuid.uuid7())
    user.email = "owner@sarj.ai"
    user.google_id = GoogleUserId("owner")
    return GooglePageStore(
        user=user,
        drive=dependency(_NoRefresh()),
        client_factory=lambda _user, _refresh: dependency(google),
    )


@pytest.fixture
async def page(store: PageStore) -> PageDetails:
    return await store.publish(_PAGE, title="Plan", html="<p>one</p>")


def _named(*people: str) -> NamedAudience:
    return NamedAudience(kind="named", people=people)


def _commenters(*emails: str) -> tuple[PageMember, ...]:
    return tuple(PageMember(email=email, role=PageRole.COMMENT) for email in emails)


def _reader(email: str) -> Mapping[str, str]:
    return {"type": "user", "role": "reader", "emailAddress": email}


async def test_new_page_is_open_to_nobody_else(store: PageStore, google: _FakeGoogle) -> None:
    google.opens_new_files_to_domain = True

    published = await store.publish(_PAGE, title="Plan", html="<p>مرحبا</p>")

    assert published.page_id == _PAGE
    assert published.access == PageAccess()
    assert google.stored[_PAGE].app_properties == {"sarjWikiPage": "1"}
    assert google.stored[_PAGE].content.decode() == "<p>مرحبا</p>"
    assert google.sharing_requests == []


async def test_repeating_a_publish_returns_the_first_page(
    store: PageStore, google: _FakeGoogle, page: PageDetails
) -> None:
    assert await store.publish(_PAGE, title="Plan", html="<p>one</p>") == page
    assert list(google.stored) == [_PAGE]


@pytest.mark.usefixtures("page")
async def test_update_keeps_the_link_the_title_and_the_audience(
    store: PageStore, google: _FakeGoogle
) -> None:
    await store.set_audience(_PAGE, _named("reader@sarj.ai"))

    updated = await store.replace_content(_PAGE, title=None, html="<p>two</p>")

    assert updated.model_dump(include={"page_id", "title"}) == {"page_id": _PAGE, "title": "Plan"}
    assert updated.access.people == _commenters("reader@sarj.ai")
    assert google.stored[_PAGE].content == b"<p>two</p>"


@pytest.mark.usefixtures("page")
async def test_audience_replaces_everyone_who_had_access(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, {"type": "anyone", "role": "reader"})
    google.share(_PAGE, {**_reader("old@sarj.ai"), "role": "writer"})
    google.share(_PAGE, _reader("Kept@sarj.ai"))
    google.share(
        _PAGE,
        {"type": "domain", "role": "reader", "domain": "sarj.ai", "allowFileDiscovery": True},
    )

    changed = await store.set_audience(
        _PAGE, NamedAudience(kind="named", people=("kept@sarj.ai",), groups=("team@sarj.ai",))
    )

    assert changed.access == PageAccess(
        people=_commenters("kept@sarj.ai"), groups=_commenters("team@sarj.ai")
    )
    (request,) = google.sharing_requests
    assert request["emailAddress"] == "team@sarj.ai"
    assert request["sendNotificationEmail"] is False


@pytest.mark.usefixtures("page")
async def test_organization_audience_is_link_only_and_only_me_closes_it(
    store: PageStore, google: _FakeGoogle
) -> None:
    opened = await store.set_audience(
        _PAGE, OrganizationAudience(kind="organization", allow_comments=False)
    )
    assert opened.access == PageAccess(organization=PageRole.VIEW)
    (request,) = google.sharing_requests
    assert request["allowFileDiscovery"] is False
    assert "sendNotificationEmail" not in request

    closed = await store.set_audience(_PAGE, OnlyMeAudience(kind="only_me"))
    assert closed.access == PageAccess()


@pytest.mark.usefixtures("page")
async def test_naming_the_owner_changes_nothing_for_them(
    store: PageStore, google: _FakeGoogle
) -> None:
    changed = await store.set_audience(_PAGE, _named("owner@sarj.ai"))

    assert changed.access == PageAccess()
    assert google.stored[_PAGE].permissions == (_OWNER,)


@pytest.mark.usefixtures("page")
async def test_access_that_cannot_be_removed_stops_before_sharing(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, _reader("folder@sarj.ai"))
    google.removal_failure = _denied(HTTPStatus.FORBIDDEN, "insufficientFilePermissions")

    with pytest.raises(PageAudienceNotAppliedError):
        await store.set_audience(_PAGE, _named("new@sarj.ai"))
    assert google.sharing_requests == []


@pytest.mark.usefixtures("page")
async def test_exhausted_quota_is_not_reported_as_refused_sharing(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, _reader("old@sarj.ai"))
    google.removal_failure = _denied(HTTPStatus.FORBIDDEN, "rateLimitExceeded")

    with pytest.raises(PageAudienceIncompleteError):
        await store.set_audience(_PAGE, OnlyMeAudience(kind="only_me"))


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize(
    "failure",
    [_denied(HTTPStatus.FORBIDDEN, "sharingRateLimitExceeded"), ProviderDeadlineError()],
    ids=["quota", "out-of-time"],
)
async def test_half_finished_audience_says_so_and_repeating_it_finishes(
    store: PageStore, google: _FakeGoogle, failure: Exception
) -> None:
    google.share(_PAGE, _reader("old@sarj.ai"))
    audience = _named("first@sarj.ai", "second@sarj.ai")
    google.sharing_failures = {"second@sarj.ai": failure}

    with pytest.raises(PageAudienceIncompleteError):
        await store.set_audience(_PAGE, audience)
    halfway = await store.read_live([_PAGE])
    assert halfway[_PAGE].access.people == _commenters("first@sarj.ai")

    google.sharing_failures = {}
    finished = await store.set_audience(_PAGE, audience)
    assert finished.access.people == _commenters("first@sarj.ai", "second@sarj.ai")


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize("status", [HTTPStatus.FORBIDDEN, HTTPStatus.BAD_REQUEST])
async def test_address_google_refuses_is_reported_as_refused(
    store: PageStore, google: _FakeGoogle, status: HTTPStatus
) -> None:
    google.sharing_failures = {"new@sarj.ai": _denied(status)}

    with pytest.raises(PageSharingRejectedError):
        await store.set_audience(_PAGE, _named("new@sarj.ai"))


@pytest.mark.usefixtures("page")
async def test_role_google_will_not_lower_sends_the_publisher_to_google_drive(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, _reader("reader@sarj.ai"))
    google.sharing_failures = {"reader@sarj.ai": _denied(HTTPStatus.FORBIDDEN)}

    with pytest.raises(PageAudienceNotAppliedError):
        await store.set_audience(_PAGE, _named("reader@sarj.ai"))


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize(
    "drive_id", [DriveId("team-drive"), None], ids=["shared-drive", "cannot-share"]
)
async def test_page_whose_access_google_hides_is_never_called_private(
    store: PageStore, google: _FakeGoogle, drive_id: DriveId | None
) -> None:
    google.stored[_PAGE] = replace(google.stored[_PAGE], permissions=None, drive_id=drive_id)

    with pytest.raises(PageSharingUnmanagedError):
        await store.set_audience(_PAGE, OnlyMeAudience(kind="only_me"))
    listed = await store.read_live([_PAGE])
    assert listed[_PAGE].access.has_other_access
    assert not listed[_PAGE].access.can_be_changed


@pytest.mark.usefixtures("page")
async def test_a_publisher_who_gave_the_file_away_keeps_their_own_access(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.stored[_PAGE] = replace(google.stored[_PAGE], owned_by_me=False)
    google.share(_PAGE, {"type": "user", "role": "writer", "emailAddress": "owner@sarj.ai"})
    before = google.stored[_PAGE]

    with pytest.raises(PageSharingUnmanagedError):
        await store.set_audience(_PAGE, OnlyMeAudience(kind="only_me"))

    assert google.stored[_PAGE] == before


@pytest.mark.parametrize(
    "failure",
    [
        _denied(HTTPStatus.FORBIDDEN, "userRateLimitExceeded"),
        _denied(HTTPStatus.TOO_MANY_REQUESTS),
        _denied(HTTPStatus.SERVICE_UNAVAILABLE),
    ],
    ids=["quota", "rate-limit", "outage"],
)
async def test_one_throttled_read_does_not_fail_the_whole_list(
    store: PageStore, google: _FakeGoogle, failure: Exception
) -> None:
    published = _StoredFile("Plan", app_properties={"sarjWikiPage": "1"})
    google.stored = {FileId(f"page-{number}"): published for number in range(3)}
    google.read_failure, google.failing_reads = failure, 1

    live = await store.read_live(list(google.stored))

    assert live.keys() == google.stored.keys()


@pytest.mark.usefixtures("page")
async def test_exhausted_quota_does_not_hide_a_page_from_the_list(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.read_failure = _denied(HTTPStatus.FORBIDDEN, "userRateLimitExceeded")

    with pytest.raises(DriveUpstreamError):
        await store.read_live([_PAGE])


@pytest.mark.usefixtures("page")
async def test_public_link_made_in_drive_is_reported(store: PageStore, google: _FakeGoogle) -> None:
    google.share(_PAGE, {"type": "anyone", "role": "reader"})

    listed = await store.read_live([_PAGE])
    assert listed[_PAGE].access.has_other_access


@pytest.mark.usefixtures("page")
async def test_trashed_page_is_no_longer_live(store: PageStore) -> None:
    assert (await store.move_to_trash(_PAGE)).title == "Plan"

    assert await store.read_live([_PAGE]) == {}
    with pytest.raises(PageNotFoundError):
        await store.replace_content(_PAGE, title=None, html="<p>two</p>")


@pytest.mark.parametrize("file_id", [FileId("plain"), FileId("missing")])
async def test_files_the_wiki_did_not_publish_are_never_touched(
    store: PageStore, google: _FakeGoogle, file_id: FileId
) -> None:
    plain = _StoredFile(name="Plain")
    google.stored[FileId("plain")] = plain

    assert await store.read_live([file_id]) == {}
    with pytest.raises(PageNotFoundError):
        await store.replace_content(file_id, title=None, html="<p>two</p>")
    with pytest.raises(PageNotFoundError):
        await store.move_to_trash(file_id)
    assert google.stored == {FileId("plain"): plain}


async def test_reading_many_pages_stays_within_the_google_batch_limit(
    google: _FakeGoogle, store: PageStore
) -> None:
    published = _StoredFile("Plan", app_properties={"sarjWikiPage": "1"})
    google.stored = {FileId(f"page-{number}"): published for number in range(250)}

    live = await store.read_live([*google.stored, FileId("unreadable")])

    assert live.keys() == google.stored.keys()


_PUBLIC_LINK = {"type": "anyone", "role": "reader"}
_EVERYONE_AT_SARJ = {"type": "domain", "role": "commenter", "domain": "sarj.ai"}


def _roles(sharing: PageSharing) -> dict[str | None, PageRole]:
    roles: dict[str | None, PageRole] = {
        access.email: access.role for access in sharing.people_and_groups
    }
    if sharing.organization is not None:
        roles["everyone at Sarj"] = sharing.organization.role
    return roles


def _role_change(
    permission_id: str, role: PageRole, *, shown_role: PageRole = PageRole.VIEW
) -> tuple[RoleChange]:
    return (
        RoleChange(
            permission_id=DrivePermissionId(permission_id), shown_role=shown_role, role=role
        ),
    )


def _new(*people: str, role: PageRole = PageRole.VIEW) -> tuple[NewGrant, ...]:
    return tuple(NewGrant(email=f"{person}@sarj.ai", role=role) for person in people)


def _from_folder(body: Mapping[str, object], *, inherited_role: str) -> Mapping[str, object]:
    inherited = {"permissionType": "file", "role": inherited_role, "inherited": True}
    return {**body, "permissionDetails": [inherited]}


@pytest.mark.usefixtures("page")
async def test_sharing_lists_everything_google_drive_allows(
    store: PageStore, google: _FakeGoogle
) -> None:
    expiry = "2027-01-03T09:00:00.000Z"
    google.share(_PAGE, {**_reader("Sara@sarj.ai"), "displayName": "Sara", "role": "writer"})
    google.share(_PAGE, {"type": "group", "role": "reader", "emailAddress": "team@sarj.ai"})
    google.share(_PAGE, {**_EVERYONE_AT_SARJ, "allowFileDiscovery": True})
    google.share(_PAGE, {**_reader("guest@example.com"), "expirationTime": expiry})
    google.share(_PAGE, {"type": "domain", "role": "reader", "domain": "example.com"})
    google.share(_PAGE, _PUBLIC_LINK)
    google.share(_PAGE, _from_folder(_reader("folder@sarj.ai"), inherited_role="reader"))

    sharing = await store.read_sharing(_PAGE)

    assert sharing.can_be_changed
    assert sharing.owner == PageOwner(email="owner@sarj.ai", name=None)
    assert sharing.people_and_groups[0] == PersonOrGroupAccess(
        permission_id=DrivePermissionId("p1"),
        role=PageRole.EDIT,
        kind=InviteeKind.PERSON,
        name="Sara",
        email="sara@sarj.ai",
        is_outside_organization=False,
        can_change_role=True,
    )
    assert [
        (access.kind, access.email, access.can_change_role) for access in sharing.people_and_groups
    ] == [
        (InviteeKind.PERSON, "sara@sarj.ai", True),
        (InviteeKind.GROUP, "team@sarj.ai", True),
        (InviteeKind.PERSON, "guest@example.com", False),
        (InviteeKind.PERSON, "folder@sarj.ai", False),
    ]
    _, _, guest, from_folder = sharing.people_and_groups
    assert guest.is_outside_organization
    assert guest.expires_at == expiry
    assert from_folder.comes_from_folder
    assert not from_folder.is_outside_organization
    assert sharing.organization is not None
    assert sharing.organization.is_searchable
    assert sharing.organization.can_change_role
    assert [(access.audience, access.domain) for access in sharing.opened_outside] == [
        (OutsideAudience.DOMAIN, "example.com"),
        (OutsideAudience.ANYONE_WITH_LINK, None),
    ]


@pytest.mark.usefixtures("page")
async def test_an_audience_the_admins_made_is_a_group_not_an_outside_domain(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(
        _PAGE,
        {
            "type": "domain",
            "role": "reader",
            "domain": "02xc343.audience.googledomains.com",
            "displayName": "Sales",
        },
    )

    sharing = await store.read_sharing(_PAGE)

    (sales,) = sharing.people_and_groups
    assert (sales.kind, sales.name, sales.email) == (InviteeKind.GROUP, "Sales", None)
    assert sales.is_outside_organization is None
    assert not sales.can_change_role
    assert sharing.opened_outside == ()
    assert (await store.read_live([_PAGE]))[_PAGE].access.has_other_access


@pytest.mark.usefixtures("page")
async def test_changing_one_person_leaves_everyone_else_as_they_were(
    store: PageStore, google: _FakeGoogle
) -> None:
    for person in ("changed", "removed", "editor"):
        google.share(_PAGE, {**_reader(f"{person}@sarj.ai"), "role": "writer"})
    google.share(_PAGE, _reader("guest@example.com"))

    changed = await store.change_sharing(
        _PAGE,
        SharingChanges(
            add=_new("new", role=PageRole.COMMENT),
            change_roles=_role_change("p1", PageRole.VIEW, shown_role=PageRole.EDIT),
            remove=(DrivePermissionId("p2"),),
        ),
    )

    assert _roles(changed) == {
        "changed@sarj.ai": PageRole.VIEW,
        "editor@sarj.ai": PageRole.EDIT,
        "guest@example.com": PageRole.VIEW,
        "new@sarj.ai": PageRole.COMMENT,
    }
    (request,) = google.sharing_requests
    assert request["sendNotificationEmail"] is False


@pytest.mark.usefixtures("page")
async def test_google_decides_whether_a_new_address_is_a_group(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.group_addresses = {"team@sarj.ai"}

    changed = await store.change_sharing(_PAGE, SharingChanges(add=_new("team", "sara")))

    assert [access.kind for access in changed.people_and_groups] == [
        InviteeKind.GROUP,
        InviteeKind.PERSON,
    ]


@pytest.mark.usefixtures("page")
async def test_opening_to_the_organization_stays_link_only(
    store: PageStore, google: _FakeGoogle
) -> None:
    changed = await store.change_sharing(_PAGE, SharingChanges(open_to_organization=PageRole.VIEW))

    assert _roles(changed) == {"everyone at Sarj": PageRole.VIEW}
    (request,) = google.sharing_requests
    assert request["allowFileDiscovery"] is False


@pytest.mark.usefixtures("page")
async def test_access_opened_outside_can_be_removed(store: PageStore, google: _FakeGoogle) -> None:
    google.share(_PAGE, _PUBLIC_LINK)
    google.share(_PAGE, {"type": "domain", "role": "reader", "domain": "example.com"})

    changed = await store.change_sharing(
        _PAGE, SharingChanges(remove=(DrivePermissionId("p1"), DrivePermissionId("p2")))
    )

    assert changed.opened_outside == ()


@pytest.mark.usefixtures("page")
async def test_changes_google_drive_already_has_are_not_sent_again(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, _reader("sara@sarj.ai"))
    google.share(_PAGE, _EVERYONE_AT_SARJ)

    changed = await store.change_sharing(
        _PAGE,
        SharingChanges(
            add=_new("sara", "owner"),
            open_to_organization=PageRole.COMMENT,
            remove=(DrivePermissionId("gone"),),
        ),
    )

    assert _roles(changed) == {"sara@sarj.ai": PageRole.VIEW, "everyone at Sarj": PageRole.COMMENT}
    assert google.sharing_requests == []


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize(
    "refused",
    [
        SharingChanges(remove=(DrivePermissionId("owner"),)),
        SharingChanges(remove=(DrivePermissionId("p4"),)),
        *(
            SharingChanges(change_roles=_role_change(permission_id, PageRole.EDIT))
            for permission_id in ("owner", "gone", "p2", "p3", "p4")
        ),
        SharingChanges(change_roles=_role_change("p1", PageRole.EDIT, shown_role=PageRole.COMMENT)),
        SharingChanges(add=_new("sara", role=PageRole.EDIT)),
        SharingChanges(add=_new("temporary")),
        SharingChanges(open_to_organization=PageRole.EDIT),
    ],
    ids=[
        "remove-owner",
        "remove-folder-access",
        "owner",
        "gone",
        "outside-person",
        "public-link",
        "folder-access",
        "role-moved",
        "added-meanwhile",
        "added-until-a-date-meanwhile",
        "opened-meanwhile",
    ],
)
async def test_access_that_is_not_what_the_form_showed_stops_before_anything_changes(
    store: PageStore, google: _FakeGoogle, refused: SharingChanges
) -> None:
    google.share(_PAGE, _reader("sara@sarj.ai"))
    google.share(_PAGE, _reader("guest@example.com"))
    google.share(_PAGE, _PUBLIC_LINK)
    google.share(_PAGE, _from_folder(_reader("folder@sarj.ai"), inherited_role="reader"))
    google.share(_PAGE, _EVERYONE_AT_SARJ)
    google.share(_PAGE, _reader("old@sarj.ai"))
    google.share(
        _PAGE, {**_reader("temporary@sarj.ai"), "expirationTime": "2027-01-03T09:00:00.000Z"}
    )
    before = google.stored[_PAGE]
    changes = refused.model_copy(
        update={
            "add": (*_new("new"), *refused.add),
            "remove": (DrivePermissionId("p6"), *refused.remove),
        }
    )

    with pytest.raises(PageSharingChangedError):
        await store.change_sharing(_PAGE, changes)

    assert google.stored[_PAGE] == before


@pytest.mark.usefixtures("page")
async def test_opening_by_link_does_not_accept_searchable_access(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, {**_EVERYONE_AT_SARJ, "allowFileDiscovery": True})

    with pytest.raises(PageSharingChangedError):
        await store.change_sharing(_PAGE, SharingChanges(open_to_organization=PageRole.COMMENT))


@pytest.mark.usefixtures("page")
async def test_a_deleted_account_does_not_count_as_access(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, {**_reader("sara@sarj.ai"), "deleted": True})

    changed = await store.change_sharing(_PAGE, SharingChanges(add=_new("sara")))

    assert _roles(changed) == {"sara@sarj.ai": PageRole.VIEW}


@pytest.mark.usefixtures("page")
async def test_someone_who_keeps_access_after_a_removal_is_reported(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.share(_PAGE, _reader("sara@sarj.ai"))
    google.ignores_removals = True

    with pytest.raises(PageAudienceNotAppliedError):
        await store.change_sharing(_PAGE, SharingChanges(remove=(DrivePermissionId("p1"),)))


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize("status", [HTTPStatus.FORBIDDEN, HTTPStatus.BAD_REQUEST])
async def test_a_role_google_refuses_is_not_reported_as_unfinished(
    store: PageStore, google: _FakeGoogle, status: HTTPStatus
) -> None:
    google.share(_PAGE, _reader("sara@sarj.ai"))
    google.sharing_failures = {"sara@sarj.ai": _denied(status)}

    with pytest.raises(PageAudienceNotAppliedError):
        await store.change_sharing(
            _PAGE, SharingChanges(change_roles=_role_change("p1", PageRole.EDIT))
        )


@pytest.mark.usefixtures("page")
@pytest.mark.parametrize(
    ("failure", "reported"),
    [
        (_denied(HTTPStatus.BAD_REQUEST), PageSharingRejectedError),
        (_denied(HTTPStatus.FORBIDDEN, "sharingRateLimitExceeded"), PageAudienceIncompleteError),
        (ProviderDeadlineError(), PageAudienceIncompleteError),
    ],
    ids=["refused-address", "quota", "out-of-time"],
)
async def test_sharing_that_stops_halfway_says_so_and_repeating_it_finishes(
    store: PageStore,
    google: _FakeGoogle,
    failure: Exception,
    reported: type[Exception],
) -> None:
    google.share(_PAGE, _reader("sara@sarj.ai"))
    changes = SharingChanges(
        change_roles=_role_change("p1", PageRole.EDIT), add=_new("first", "second")
    )
    google.sharing_failures = {"second@sarj.ai": failure}

    with pytest.raises(reported):
        await store.change_sharing(_PAGE, changes)
    halfway = {"sara@sarj.ai": PageRole.EDIT, "first@sarj.ai": PageRole.VIEW}
    assert _roles(await store.read_sharing(_PAGE)) == halfway

    google.sharing_failures = {}
    finished = await store.change_sharing(_PAGE, changes)
    assert _roles(finished) == {**halfway, "second@sarj.ai": PageRole.VIEW}


@pytest.mark.usefixtures("page")
async def test_a_publisher_who_gave_the_file_away_cannot_change_its_sharing(
    store: PageStore, google: _FakeGoogle
) -> None:
    google.stored[_PAGE] = replace(google.stored[_PAGE], owned_by_me=False)

    assert await store.read_sharing(_PAGE) == PageSharing(can_be_changed=False)
    with pytest.raises(PageSharingUnmanagedError):
        await store.change_sharing(_PAGE, SharingChanges(open_to_organization=PageRole.VIEW))
    assert google.stored[_PAGE].permissions == (_OWNER,)
