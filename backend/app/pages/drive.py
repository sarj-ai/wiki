import asyncio
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from io import BytesIO
from itertools import batched
from typing import TYPE_CHECKING, Final, Protocol, override

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload
from httplib2 import HttpLib2Error
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.config import settings
from app.drive.google_schemas import GoogleFile, GooglePermission
from app.drive.retry import (
    ThrottledBatchError,
    drive_throttled_batch_retry,
    execute_batch_with_retry,
    execute_with_retry,
    is_retryable_provider_status,
)
from app.drive.schemas import MIME_HTML
from app.drive.service import DriveService, GoogleRefreshHandler, reuse_drive_client
from app.files.errors import DriveUpstreamError
from app.files.service import (
    PUBLISHED_PAGE_PROPERTY,
    PUBLISHED_PAGE_VALUE,
    drive_upstream_error,
    is_published_page,
)
from app.identifiers import DrivePermissionId, FileId
from app.models.user import User
from app.pages.errors import (
    PageAudienceIncompleteError,
    PageAudienceNotAppliedError,
    PageNotFoundError,
    PageSharingChangedError,
    PageSharingRejectedError,
    PageSharingUnmanagedError,
)
from app.pages.schemas import (
    DriveAccess,
    InviteeKind,
    NamedAudience,
    OnlyMeAudience,
    OrganizationAccess,
    OrganizationAudience,
    OutsideAccess,
    OutsideAudience,
    PageAccess,
    PageAudience,
    PageDetails,
    PageMember,
    PageOwner,
    PageRole,
    PageSharing,
    PersonOrGroupAccess,
    SharingChanges,
)


if TYPE_CHECKING:
    from googleapiclient._apis.drive.v3.resources import DriveResource
    from googleapiclient._apis.drive.v3.schemas import File, Permission
    from googleapiclient.http import BatchHttpRequest, HttpRequest

_FIELDS = (
    "id,name,mimeType,driveId,ownedByMe,modifiedTime,trashed,appProperties,"
    "permissions(id,type,role,emailAddress,displayName,domain,allowFileDiscovery,deleted,"
    "expirationTime,permissionDetails(permissionType,role,inherited))"
)
_MAX_BATCH_REQUESTS = 100
_TARGET_AUDIENCE_SUFFIX = ".audience.googledomains.com"
_QUOTA_403_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "sharingRateLimitExceeded"}
)
_ROLES: Final[Mapping[str, PageRole]] = {
    "reader": PageRole.VIEW,
    "commenter": PageRole.COMMENT,
    "writer": PageRole.EDIT,
}
_GOOGLE_ROLES: Final[Mapping[PageRole, str]] = {role: name for name, role in _ROLES.items()}


class _GeneratedIds(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    ids: tuple[FileId, ...] = Field(min_length=1, max_length=1)


class _GooglePage(GoogleFile):
    owned_by_me: StrictBool = Field(default=False, alias="ownedByMe")
    permissions: list[GooglePermission] | None = None

    @property
    def manageable_permissions(self) -> list[GooglePermission] | None:
        return self.permissions if self.owned_by_me else None


@dataclass(frozen=True, slots=True)
class _Grantee:
    type: str
    address: str


type _BatchCallback = Callable[[str, object, BaseException | None], None]


class _BatchFactory(Protocol):
    def new_batch_http_request(self, callback: _BatchCallback) -> BatchHttpRequest: ...


class PageStore(Protocol):
    async def new_file_id(self) -> FileId: ...

    async def publish(self, file_id: FileId, *, title: str, html: str) -> PageDetails: ...

    async def replace_content(
        self, file_id: FileId, *, title: str | None, html: str
    ) -> PageDetails: ...

    async def read_live(self, file_ids: Sequence[FileId]) -> dict[FileId, PageDetails]: ...

    async def set_audience(self, file_id: FileId, audience: PageAudience) -> PageDetails: ...

    async def read_sharing(self, file_id: FileId) -> PageSharing: ...

    async def change_sharing(self, file_id: FileId, changes: SharingChanges) -> PageSharing: ...

    async def move_to_trash(self, file_id: FileId) -> PageDetails: ...


class GooglePageStore(PageStore):
    def __init__(
        self,
        *,
        user: User,
        drive: DriveService,
        client_factory: Callable[[User, GoogleRefreshHandler | None], DriveResource] | None = None,
    ) -> None:
        self._user = user
        self._drive = drive
        self._client_factory = client_factory
        self._clients: dict[int, DriveResource] = {}

    @override
    async def new_file_id(self) -> FileId:
        return await asyncio.to_thread(self._new_file_id_sync)

    @override
    async def publish(self, file_id: FileId, *, title: str, html: str) -> PageDetails:
        return await asyncio.to_thread(self._publish_sync, file_id, title, html)

    @override
    async def replace_content(
        self, file_id: FileId, *, title: str | None, html: str
    ) -> PageDetails:
        return await asyncio.to_thread(self._replace_content_sync, file_id, title, html)

    @override
    async def read_live(self, file_ids: Sequence[FileId]) -> dict[FileId, PageDetails]:
        if not file_ids:
            return {}
        batches = await asyncio.gather(
            *(
                asyncio.to_thread(self._read_live_sync, batch)
                for batch in batched(file_ids, _MAX_BATCH_REQUESTS, strict=False)
            )
        )
        return {file_id: page for batch in batches for file_id, page in batch.items()}

    @override
    async def set_audience(self, file_id: FileId, audience: PageAudience) -> PageDetails:
        return await asyncio.to_thread(self._set_audience_sync, file_id, audience)

    @override
    async def read_sharing(self, file_id: FileId) -> PageSharing:
        return _page_sharing(await asyncio.to_thread(self._get_sync, file_id))

    @override
    async def change_sharing(self, file_id: FileId, changes: SharingChanges) -> PageSharing:
        return await asyncio.to_thread(self._change_sharing_sync, file_id, changes)

    @override
    async def move_to_trash(self, file_id: FileId) -> PageDetails:
        return await asyncio.to_thread(self._move_to_trash_sync, file_id)

    def _new_file_id_sync(self) -> FileId:
        generated = _read(
            self._client().files().generateIds(count=1, space="drive", type="files"),
            _GeneratedIds,
        )
        return generated.ids[0]

    def _publish_sync(self, file_id: FileId, title: str, html: str) -> PageDetails:
        body: File = {
            "id": file_id,
            "name": title,
            "mimeType": MIME_HTML,
            "appProperties": {PUBLISHED_PAGE_PROPERTY: PUBLISHED_PAGE_VALUE},
        }
        try:
            page = _read(
                self._client()
                .files()
                .create(
                    body=body,
                    media_body=_html_media(html),
                    fields=_FIELDS,
                    ignoreDefaultVisibility=True,
                ),
                _GooglePage,
            )
        except DriveUpstreamError as exc:
            already_published = exc.http_status == HTTPStatus.CONFLICT
            if not already_published:
                raise
            return _page_details(self._get_sync(file_id))
        return _page_details(_require_live_page(page))

    def _replace_content_sync(self, file_id: FileId, title: str | None, html: str) -> PageDetails:
        self._get_sync(file_id)
        body: File = {} if title is None else {"name": title}
        page = _read(
            self._client()
            .files()
            .update(
                fileId=file_id,
                body=body,
                media_body=_html_media(html),
                fields=_FIELDS,
                supportsAllDrives=True,
            ),
            _GooglePage,
        )
        return _page_details(_require_live_page(page))

    def _get_sync(self, file_id: FileId) -> _GooglePage:
        try:
            page = _read(
                self._client().files().get(fileId=file_id, fields=_FIELDS, supportsAllDrives=True),
                _GooglePage,
            )
        except DriveUpstreamError as exc:
            if exc.http_status == HTTPStatus.NOT_FOUND:
                raise PageNotFoundError from None
            raise
        return _require_live_page(page)

    def _read_live_sync(self, file_ids: Sequence[FileId]) -> dict[FileId, PageDetails]:
        pages: dict[FileId, PageDetails] = {}
        try:
            self._read_unanswered(set(file_ids), pages)
        except ThrottledBatchError:
            raise DriveUpstreamError(HTTPStatus.BAD_GATEWAY) from None
        return pages

    @drive_throttled_batch_retry
    def _read_unanswered(self, unanswered: set[FileId], pages: dict[FileId, PageDetails]) -> None:
        client = self._client()
        failures: list[BaseException] = []
        throttled: list[HttpError] = []

        def collect(request_id: str, response: object, exception: BaseException | None) -> None:
            if exception is None:
                page = _GooglePage.model_validate(response)
                if _is_live_page(page):
                    pages[page.id] = _page_details(page)
            elif isinstance(exception, HttpError) and _is_throttled(exception):
                throttled.append(exception)
                return
            elif not _is_unreadable(exception):
                failures.append(exception)
            unanswered.discard(FileId(request_id))

        batch = _new_batch(client, collect)
        for file_id in unanswered:
            batch.add(
                client.files().get(fileId=file_id, fields=_FIELDS, supportsAllDrives=True),
                request_id=file_id,
            )
        with _translated_drive_errors():
            execute_batch_with_retry(batch)
        if failures:
            raise DriveUpstreamError(HTTPStatus.BAD_GATEWAY)
        if throttled:
            raise ThrottledBatchError(throttled[-1])

    def _set_audience_sync(self, file_id: FileId, audience: PageAudience) -> PageDetails:
        page = self._get_sync(file_id)
        if (permissions := page.manageable_permissions) is None:
            raise PageSharingUnmanagedError
        try:
            self._remove_then_grant_access(file_id, permissions, _wanted_roles(audience))
            return _page_details(self._get_sync(file_id))
        except DriveUpstreamError, OSError, HttpLib2Error:
            raise PageAudienceIncompleteError from None

    def _remove_then_grant_access(
        self, file_id: FileId, permissions: Sequence[GooglePermission], wanted: dict[_Grantee, str]
    ) -> None:
        kept: dict[_Grantee, GooglePermission] = {}
        for permission in permissions:
            grantee = _grantee(permission)
            if permission.role == "owner":
                wanted.pop(grantee, None)
            elif grantee in wanted and not permission.allow_file_discovery:
                kept[grantee] = permission
            else:
                self._remove_permission(file_id, permission.id)
        for grantee, role in wanted.items():
            existing = kept.get(grantee)
            if existing is None:
                self._add_permission(file_id, grantee, role)
            elif existing.role != role:
                self._change_role(file_id, existing.id, role)

    def _change_sharing_sync(self, file_id: FileId, changes: SharingChanges) -> PageSharing:
        page = self._get_sync(file_id)
        if (permissions := page.manageable_permissions) is None:
            raise PageSharingUnmanagedError
        sharing_now = _page_sharing(page)
        _require_changeable(permissions, sharing_now, changes)
        new_access = _access_to_add(sharing_now, changes)
        listed = {permission.id for permission in permissions}
        try:
            for permission_id in changes.remove:
                if permission_id in listed:
                    self._remove_permission(file_id, permission_id)
            for change in changes.change_roles:
                self._change_role(file_id, change.permission_id, _GOOGLE_ROLES[change.role])
            for grantee, role in new_access.items():
                self._add_permission(file_id, grantee, _GOOGLE_ROLES[role])
            sharing = _page_sharing(self._get_sync(file_id))
        except DriveUpstreamError, OSError, HttpLib2Error:
            raise PageAudienceIncompleteError from None
        _require_applied(sharing, changes)
        return sharing

    def _remove_permission(self, file_id: FileId, permission_id: DrivePermissionId) -> None:
        try:
            _send(
                self._client()
                .permissions()
                .delete(fileId=file_id, permissionId=permission_id, supportsAllDrives=True)
            )
        except DriveUpstreamError as exc:
            if _is_sharing_refusal(exc):
                raise PageAudienceNotAppliedError from None
            if exc.http_status != HTTPStatus.NOT_FOUND:
                raise

    def _add_permission(self, file_id: FileId, grantee: _Grantee, role: str) -> None:
        permissions = self._client().permissions()
        if grantee.type == "domain":
            body: Permission = {
                "type": "domain",
                "domain": grantee.address,
                "role": role,
                "allowFileDiscovery": False,
            }
            request = permissions.create(fileId=file_id, body=body, supportsAllDrives=True)
        else:
            request = permissions.create(
                fileId=file_id,
                body={"type": grantee.type, "emailAddress": grantee.address, "role": role},
                sendNotificationEmail=False,
                supportsAllDrives=True,
            )
        try:
            _send(request)
        except DriveUpstreamError as exc:
            if exc.http_status == HTTPStatus.NOT_FOUND:
                raise PageNotFoundError from None
            if _is_sharing_refusal(exc):
                raise PageSharingRejectedError from None
            raise

    def _change_role(self, file_id: FileId, permission_id: DrivePermissionId, role: str) -> None:
        try:
            _send(
                self._client()
                .permissions()
                .update(
                    fileId=file_id,
                    permissionId=permission_id,
                    body={"role": role},
                    supportsAllDrives=True,
                )
            )
        except DriveUpstreamError as exc:
            if _is_sharing_refusal(exc):
                raise PageAudienceNotAppliedError from None
            raise

    def _move_to_trash_sync(self, file_id: FileId) -> PageDetails:
        page = self._get_sync(file_id)
        _send(
            self._client()
            .files()
            .update(fileId=file_id, body={"trashed": True}, fields="id", supportsAllDrives=True)
        )
        return _page_details(page)

    def _client(self) -> DriveResource:
        return reuse_drive_client(
            self._user,
            self._clients,
            refresh_handler=self._drive.google_refresh_handler,
            client_factory=self._client_factory,
        )


def _is_refusal(error: DriveUpstreamError) -> bool:
    return error.http_status == HTTPStatus.FORBIDDEN and error.reason not in _QUOTA_403_REASONS


def _is_sharing_refusal(error: DriveUpstreamError) -> bool:
    return _is_refusal(error) or error.http_status == HTTPStatus.BAD_REQUEST


def _is_throttled(exception: HttpError) -> bool:
    error = drive_upstream_error(exception)
    return error.reason in _QUOTA_403_REASONS or is_retryable_provider_status(error.http_status)


def _is_unreadable(exception: BaseException) -> bool:
    if not isinstance(exception, HttpError):
        return False
    error = drive_upstream_error(exception)
    return error.http_status == HTTPStatus.NOT_FOUND or _is_refusal(error)


def _html_media(html: str) -> MediaIoBaseUpload:
    return MediaIoBaseUpload(BytesIO(html.encode()), mimetype=MIME_HTML, resumable=False)


def _is_live_page(page: _GooglePage) -> bool:
    return not page.trashed and is_published_page(page.mime_type, page.app_properties)


def _require_live_page(page: _GooglePage) -> _GooglePage:
    if not _is_live_page(page):
        raise PageNotFoundError
    return page


def _grantee(permission: GooglePermission) -> _Grantee:
    address = permission.domain if permission.type == "domain" else permission.email_address
    return _Grantee(type=permission.type, address=(address or "").lower())


def _wanted_roles(audience: PageAudience) -> dict[_Grantee, str]:
    match audience:
        case OnlyMeAudience():
            return {}
        case NamedAudience():
            role = _google_role(allow_comments=audience.allow_comments)
            return {
                **{_Grantee("user", person): role for person in audience.people},
                **{_Grantee("group", group): role for group in audience.groups},
            }
        case OrganizationAudience():
            return {
                _Grantee("domain", settings.ALLOWED_DOMAIN): _google_role(
                    allow_comments=audience.allow_comments
                )
            }


def _google_role(*, allow_comments: bool) -> str:
    return "commenter" if allow_comments else "reader"


def _page_details(page: _GooglePage) -> PageDetails:
    return PageDetails(
        page_id=page.id,
        title=page.name,
        modified_time=page.modified_time,
        access=_page_access(_page_sharing(page)),
    )


def _page_access(sharing: PageSharing) -> PageAccess:
    if not sharing.can_be_changed:
        return PageAccess(has_other_access=True, can_be_changed=False)
    people: list[PageMember] = []
    groups: list[PageMember] = []
    has_other_access = bool(sharing.opened_outside)
    for access in sharing.people_and_groups:
        if access.email is None:
            has_other_access = True
        elif access.kind is InviteeKind.PERSON:
            people.append(PageMember(email=access.email, role=access.role))
        else:
            groups.append(PageMember(email=access.email, role=access.role))
    organization = sharing.organization
    if organization is not None and organization.is_searchable:
        organization = None
        has_other_access = True
    return PageAccess(
        people=tuple(sorted(people, key=lambda member: member.email)),
        groups=tuple(sorted(groups, key=lambda member: member.email)),
        organization=None if organization is None else organization.role,
        has_other_access=has_other_access,
    )


def _require_changeable(
    permissions: Sequence[GooglePermission], sharing: PageSharing, changes: SharingChanges
) -> None:
    for permission in permissions:
        is_fixed = permission.role == "owner" or _comes_from_folder(permission)
        if is_fixed and permission.id in changes.remove:
            raise PageSharingChangedError
    changeable_roles = {
        access.permission_id: access.role
        for access in (*sharing.people_and_groups, sharing.organization)
        if access is not None and access.can_change_role
    }
    for change in changes.change_roles:
        if changeable_roles.get(change.permission_id) not in {change.shown_role, change.role}:
            raise PageSharingChangedError


def _access_to_add(sharing: PageSharing, changes: SharingChanges) -> dict[_Grantee, PageRole]:
    missing: dict[_Grantee, PageRole] = {}
    invited = {access.email: access for access in sharing.people_and_groups}
    owner_email = None if sharing.owner is None else sharing.owner.email
    for grant in changes.add:
        access = invited.get(grant.email)
        if access is not None:
            _require_exactly(access, grant.role)
        elif grant.email != owner_email:
            missing[_Grantee("user", grant.email)] = grant.role
    if changes.open_to_organization is not None:
        if sharing.organization is not None:
            _require_exactly(sharing.organization, changes.open_to_organization)
        else:
            missing[_Grantee("domain", settings.ALLOWED_DOMAIN)] = changes.open_to_organization
    return missing


def _require_exactly(access: DriveAccess, role: PageRole) -> None:
    if access.role is not role or access.is_searchable or access.expires_at is not None:
        raise PageSharingChangedError


def _require_applied(sharing: PageSharing, changes: SharingChanges) -> None:
    every_access: tuple[DriveAccess | None, ...] = (
        *sharing.people_and_groups,
        sharing.organization,
        *sharing.opened_outside,
    )
    roles = {access.permission_id: access.role for access in every_access if access is not None}
    if any(permission_id in roles for permission_id in changes.remove) or any(
        roles.get(change.permission_id) is not change.role for change in changes.change_roles
    ):
        raise PageAudienceNotAppliedError


def _page_sharing(page: _GooglePage) -> PageSharing:
    if (permissions := page.manageable_permissions) is None:
        return PageSharing(can_be_changed=False)
    owner: PageOwner | None = None
    people_and_groups: list[PersonOrGroupAccess] = []
    organization: OrganizationAccess | None = None
    opened_outside: list[OutsideAccess] = []
    for permission in permissions:
        if permission.deleted:
            continue
        if permission.role == "owner":
            if permission.email_address:
                owner = PageOwner(email=permission.email_address, name=permission.display_name)
        elif permission.type in {"user", "group"} or _is_target_audience(permission):
            people_and_groups.append(_person_or_group_access(permission))
        elif _grantee(permission) == _Grantee("domain", settings.ALLOWED_DOMAIN):
            organization = _organization_access(permission)
        else:
            opened_outside.append(_outside_access(permission))
    return PageSharing(
        owner=owner,
        people_and_groups=tuple(people_and_groups),
        organization=organization,
        opened_outside=tuple(opened_outside),
    )


def _person_or_group_access(permission: GooglePermission) -> PersonOrGroupAccess:
    email = permission.email_address.lower() if permission.email_address else None
    is_outside = None if email is None else not email.endswith(f"@{settings.ALLOWED_DOMAIN}")
    comes_from_folder = _comes_from_folder(permission)
    return PersonOrGroupAccess(
        permission_id=permission.id,
        role=_page_role(permission),
        comes_from_folder=comes_from_folder,
        is_searchable=permission.allow_file_discovery is True,
        expires_at=permission.expiration_time,
        kind=InviteeKind.PERSON if permission.type == "user" else InviteeKind.GROUP,
        name=permission.display_name,
        email=email,
        is_outside_organization=is_outside,
        can_change_role=is_outside is False and not comes_from_folder,
    )


def _organization_access(permission: GooglePermission) -> OrganizationAccess:
    comes_from_folder = _comes_from_folder(permission)
    return OrganizationAccess(
        permission_id=permission.id,
        role=_page_role(permission),
        comes_from_folder=comes_from_folder,
        is_searchable=permission.allow_file_discovery is True,
        expires_at=permission.expiration_time,
        can_change_role=not comes_from_folder,
    )


def _outside_access(permission: GooglePermission) -> OutsideAccess:
    is_domain = permission.type == "domain"
    return OutsideAccess(
        permission_id=permission.id,
        role=_page_role(permission),
        comes_from_folder=_comes_from_folder(permission),
        is_searchable=permission.allow_file_discovery is True,
        expires_at=permission.expiration_time,
        audience=OutsideAudience.DOMAIN if is_domain else OutsideAudience.ANYONE_WITH_LINK,
        domain=permission.domain,
    )


def _is_target_audience(permission: GooglePermission) -> bool:
    return permission.type == "domain" and (permission.domain or "").endswith(
        _TARGET_AUDIENCE_SUFFIX
    )


def _comes_from_folder(permission: GooglePermission) -> bool:
    return any(detail.inherited for detail in permission.permission_details)


def _page_role(permission: GooglePermission) -> PageRole:
    return _ROLES.get(permission.role, PageRole.EDIT)


def _read[Reply: BaseModel](request: HttpRequest, reply: type[Reply]) -> Reply:
    with _translated_drive_errors():
        return reply.model_validate(execute_with_retry(request))


def _send(request: HttpRequest) -> None:
    with _translated_drive_errors():
        execute_with_retry(request)


def _new_batch(factory: _BatchFactory, callback: _BatchCallback) -> BatchHttpRequest:
    return factory.new_batch_http_request(callback=callback)


@contextmanager
def _translated_drive_errors() -> Generator[None]:
    try:
        yield
    except HttpError as exc:
        raise drive_upstream_error(exc) from None
