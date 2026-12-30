from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import override
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.identifiers import FileId, GoogleUserId, UploadId, UserId
from app.models.user import User
from app.pages.drive import PageStore
from app.pages.errors import (
    PageAudienceUnnamedError,
    PageContentInvalidError,
    PageNotFoundError,
    PageUploadNotFoundError,
)
from app.pages.registry import PostgresPageRegistry
from app.pages.schemas import (
    NamedAudience,
    OnlyMeAudience,
    PageAccess,
    PageAudience,
    PageDetails,
    PageSharing,
    PageUpload,
    SharingChanges,
)
from app.pages.service import MAX_LISTED_PAGES, DrivePagesService, PagesService
from app.pages.uploads import PageUploads
from tests.test_task_source_dedupe_postgres import _qa_engine


_UPLOAD = UploadId(uuid.uuid7())


@dataclass
class _Store(PageStore):
    live: dict[FileId, str] = field(default_factory=dict)
    loses_next_response: bool = False

    @override
    async def new_file_id(self) -> FileId:
        return FileId(uuid.uuid7().hex)

    @override
    async def publish(self, file_id: FileId, *, title: str, html: str) -> PageDetails:
        self.live.setdefault(file_id, html)
        if self.loses_next_response:
            self.loses_next_response = False
            raise TimeoutError
        return _details(file_id, title)

    @override
    async def read_live(self, file_ids: Sequence[FileId]) -> dict[FileId, PageDetails]:
        return {file_id: _details(file_id, "Page") for file_id in file_ids if file_id in self.live}

    @override
    async def replace_content(
        self, file_id: FileId, *, title: str | None, html: str
    ) -> PageDetails:
        self.live[file_id] = html
        return _details(file_id, title or "Page")

    @override
    async def set_audience(self, file_id: FileId, audience: PageAudience) -> PageDetails:
        assert audience.kind == "only_me"
        return _details(file_id, "Page")

    @override
    async def read_sharing(self, file_id: FileId) -> PageSharing:
        return PageSharing(can_be_changed=file_id in self.live)

    @override
    async def change_sharing(self, file_id: FileId, changes: SharingChanges) -> PageSharing:
        assert changes == SharingChanges()
        return await self.read_sharing(file_id)

    @override
    async def move_to_trash(self, file_id: FileId) -> PageDetails:
        self.live.pop(file_id)
        return _details(file_id, "Page")


def _details(file_id: FileId, title: str) -> PageDetails:
    return PageDetails(page_id=file_id, title=title, modified_time=None, access=PageAccess())


@dataclass(frozen=True)
class _Uploads(PageUploads):
    owner: UserId
    failure: Exception | None = None

    @override
    async def sign(self, owner: UserId) -> PageUpload:
        raise NotImplementedError

    @override
    async def load_html(self, owner: UserId, upload_id: UploadId) -> str:
        if self.failure is not None:
            raise self.failure
        if owner != self.owner:
            raise PageUploadNotFoundError
        return "<p>page</p>"


@dataclass(frozen=True)
class _Lab:
    sessions: async_sessionmaker[AsyncSession]
    owner: UserId
    other: UserId
    store: _Store

    async def run[Result](
        self,
        operation: Callable[[PagesService], Awaitable[Result]],
        *,
        caller: UserId | None = None,
        upload_failure: Exception | None = None,
    ) -> Result:
        async with self.sessions() as db:
            result = await operation(
                DrivePagesService(
                    owner=caller or self.owner,
                    registry=PostgresPageRegistry(db),
                    store=self.store,
                    uploads=_Uploads(self.owner, upload_failure),
                )
            )
            assert not db.in_transaction()
            return result

    async def publish(self, upload_id: UploadId = _UPLOAD) -> PageDetails:
        return await self.run(lambda pages: pages.publish(upload_id, title="Plan"))


@pytest.fixture
async def lab() -> AsyncGenerator[_Lab]:
    engine = _qa_engine()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    owner, other = UserId(uuid.uuid7()), UserId(uuid.uuid7())
    try:
        async with sessions.begin() as db:
            db.add_all(
                User(
                    id=user_id,
                    google_id=GoogleUserId(str(user_id)),
                    email=f"{user_id}@example.test",
                )
                for user_id in (owner, other)
            )
        yield _Lab(sessions, owner, other, _Store())
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id.in_((owner, other))))
        await engine.dispose()


async def test_retry_after_a_lost_response_does_not_publish_twice(lab: _Lab) -> None:
    lab.store.loses_next_response = True
    with pytest.raises(TimeoutError):
        await lab.publish()

    page = await lab.publish()

    assert lab.store.live == {page.page_id: "<p>page</p>"}


async def test_concurrent_publishes_of_one_upload_agree_on_the_page(lab: _Lab) -> None:
    published = await asyncio.gather(*(lab.publish() for _ in range(8)))

    assert len({page.page_id for page in published}) == 1
    assert len(lab.store.live) == 1


async def test_another_user_cannot_publish_the_owners_upload(lab: _Lab) -> None:
    with pytest.raises(PageUploadNotFoundError):
        await lab.run(lambda pages: pages.publish(_UPLOAD, title="Plan"), caller=lab.other)
    assert lab.store.live == {}


type _PageOperation = Callable[[PagesService, FileId], Awaitable[object]]

_OWNER_OPERATIONS: Mapping[str, _PageOperation] = {
    "update": lambda pages, page_id: pages.replace_content(page_id, _UPLOAD, title=None),
    "audience": lambda pages, page_id: pages.set_audience(page_id, OnlyMeAudience(kind="only_me")),
    "read": lambda pages, page_id: pages.read(page_id),
    "read-sharing": lambda pages, page_id: pages.read_sharing(page_id),
    "change-sharing": lambda pages, page_id: pages.change_sharing(page_id, SharingChanges()),
    "delete": lambda pages, page_id: pages.move_to_trash(page_id),
    "list-from": lambda pages, page_id: pages.list_owned(after=page_id),
}


@pytest.mark.parametrize("operation", _OWNER_OPERATIONS.values(), ids=_OWNER_OPERATIONS.keys())
async def test_another_user_cannot_touch_the_owners_page(
    lab: _Lab, operation: _PageOperation
) -> None:
    page = await lab.publish()

    with pytest.raises(PageNotFoundError):
        await lab.run(lambda pages: operation(pages, page.page_id), caller=lab.other)
    listed = await lab.run(lambda pages: pages.list_owned(after=None), caller=lab.other)
    assert listed.pages == ()
    assert lab.store.live == {page.page_id: "<p>page</p>"}


async def test_a_page_deleted_in_google_drive_cannot_be_read(lab: _Lab) -> None:
    page = await lab.publish()
    assert (await lab.run(lambda pages: pages.read(page.page_id))).page_id == page.page_id

    lab.store.live.pop(page.page_id)

    with pytest.raises(PageNotFoundError):
        await lab.run(lambda pages: pages.read(page.page_id))


async def test_audience_without_names_is_refused_instead_of_closing_the_page(lab: _Lab) -> None:
    page = await lab.publish()
    unnamed = NamedAudience(kind="named", allow_comments=False)

    with pytest.raises(PageAudienceUnnamedError):
        await lab.run(lambda pages: pages.set_audience(page.page_id, unnamed))


async def test_unusable_upload_publishes_nothing(lab: _Lab) -> None:
    with pytest.raises(PageContentInvalidError):
        await lab.run(
            lambda pages: pages.publish(_UPLOAD, title="Plan"),
            upload_failure=PageContentInvalidError(),
        )
    listed = await lab.run(lambda pages: pages.list_owned(after=None))
    assert listed.pages == ()
    assert listed.next_cursor is None


async def test_older_pages_stay_reachable_behind_a_full_batch_of_deleted_ones(lab: _Lab) -> None:
    oldest = [await lab.publish(UploadId(uuid.uuid7())) for _ in range(2)]
    for _ in range(MAX_LISTED_PAGES):
        newer = await lab.publish(UploadId(uuid.uuid7()))
        lab.store.live.pop(newer.page_id)

    first = await lab.run(lambda pages: pages.list_owned(after=None))
    assert first.pages == ()
    assert first.next_cursor is not None

    rest = await lab.run(lambda pages: pages.list_owned(after=first.next_cursor))
    assert [page.page_id for page in rest.pages] == [page.page_id for page in reversed(oldest)]
    assert rest.next_cursor is None


async def test_registry_lists_every_owners_pages_newest_first(lab: _Lab) -> None:
    older, newer = (FileId(uuid.uuid7().hex) for _ in range(2))
    async with lab.sessions() as db:
        registry = PostgresPageRegistry(db)
        await registry.reserve(lab.owner, UploadId(uuid.uuid7()), older)
        await registry.reserve(lab.other, UploadId(uuid.uuid7()), newer)

        listed = await registry.list_newest(limit=100)

        assert not db.in_transaction()
    mine = [page for page in listed if page.file_id in {older, newer}]
    assert [(page.file_id, page.owner_email) for page in mine] == [
        (newer, f"{lab.other}@example.test"),
        (older, f"{lab.owner}@example.test"),
    ]
