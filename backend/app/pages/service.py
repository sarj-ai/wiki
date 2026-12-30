from dataclasses import dataclass
from typing import Protocol, override

from app.identifiers import FileId, UploadId, UserId
from app.pages.drive import PageStore
from app.pages.errors import PageAudienceUnnamedError, PageNotFoundError
from app.pages.registry import PageRegistry
from app.pages.schemas import (
    NamedAudience,
    PageAudience,
    PageDetails,
    PageSharing,
    PageUpload,
    SharingChanges,
)
from app.pages.uploads import PageUploads


MAX_LISTED_PAGES = 50


@dataclass(frozen=True, slots=True)
class OwnedPages:
    pages: tuple[PageDetails, ...]
    next_cursor: FileId | None


class PagesService(Protocol):
    async def sign_upload(self) -> PageUpload: ...

    async def publish(self, upload_id: UploadId, *, title: str) -> PageDetails: ...

    async def replace_content(
        self, page_id: FileId, upload_id: UploadId, *, title: str | None
    ) -> PageDetails: ...

    async def read(self, page_id: FileId) -> PageDetails: ...

    async def set_audience(self, page_id: FileId, audience: PageAudience) -> PageDetails: ...

    async def read_sharing(self, page_id: FileId) -> PageSharing: ...

    async def change_sharing(self, page_id: FileId, changes: SharingChanges) -> PageSharing: ...

    async def list_owned(self, *, after: FileId | None) -> OwnedPages: ...

    async def move_to_trash(self, page_id: FileId) -> PageDetails: ...


class DrivePagesService(PagesService):
    def __init__(
        self, *, owner: UserId, registry: PageRegistry, store: PageStore, uploads: PageUploads
    ) -> None:
        self._owner = owner
        self._registry = registry
        self._store = store
        self._uploads = uploads

    @override
    async def sign_upload(self) -> PageUpload:
        return await self._uploads.sign(self._owner)

    @override
    async def publish(self, upload_id: UploadId, *, title: str) -> PageDetails:
        html = await self._uploads.load_html(self._owner, upload_id)
        file_id = await self._registry.find_by_upload(self._owner, upload_id)
        if file_id is None:
            file_id = await self._registry.reserve(
                self._owner, upload_id, await self._store.new_file_id()
            )
        return await self._store.publish(file_id, title=title, html=html)

    @override
    async def replace_content(
        self, page_id: FileId, upload_id: UploadId, *, title: str | None
    ) -> PageDetails:
        await self._require_owner(page_id)
        return await self._store.replace_content(
            page_id, title=title, html=await self._uploads.load_html(self._owner, upload_id)
        )

    @override
    async def read(self, page_id: FileId) -> PageDetails:
        await self._require_owner(page_id)
        page = (await self._store.read_live([page_id])).get(page_id)
        if page is None:
            raise PageNotFoundError
        return page

    @override
    async def set_audience(self, page_id: FileId, audience: PageAudience) -> PageDetails:
        if isinstance(audience, NamedAudience) and not (audience.people or audience.groups):
            raise PageAudienceUnnamedError
        await self._require_owner(page_id)
        return await self._store.set_audience(page_id, audience)

    @override
    async def read_sharing(self, page_id: FileId) -> PageSharing:
        await self._require_owner(page_id)
        return await self._store.read_sharing(page_id)

    @override
    async def change_sharing(self, page_id: FileId, changes: SharingChanges) -> PageSharing:
        await self._require_owner(page_id)
        return await self._store.change_sharing(page_id, changes)

    @override
    async def list_owned(self, *, after: FileId | None) -> OwnedPages:
        if after is not None:
            await self._require_owner(after)
        file_ids = await self._registry.list_owned(
            self._owner, after=after, limit=MAX_LISTED_PAGES + 1
        )
        listed = file_ids[:MAX_LISTED_PAGES]
        live = await self._store.read_live(listed)
        return OwnedPages(
            pages=tuple(live[file_id] for file_id in listed if file_id in live),
            next_cursor=listed[-1] if len(file_ids) > len(listed) else None,
        )

    @override
    async def move_to_trash(self, page_id: FileId) -> PageDetails:
        await self._require_owner(page_id)
        return await self._store.move_to_trash(page_id)

    async def _require_owner(self, page_id: FileId) -> None:
        if not await self._registry.is_owner(self._owner, page_id):
            raise PageNotFoundError
