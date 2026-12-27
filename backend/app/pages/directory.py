from typing import Protocol, override

from app.identifiers import UserId
from app.pages.drive import PageStore
from app.pages.registry import PageRegistry, RegisteredPage
from app.pages.schemas import PageDetails, PageOwner, VisiblePage, VisiblePages


MAX_CHECKED_PAGES = 500


class PageDirectory(Protocol):
    async def list_visible(self) -> VisiblePages: ...


class DrivePageDirectory(PageDirectory):
    def __init__(self, *, viewer: UserId, registry: PageRegistry, store: PageStore) -> None:
        self._viewer = viewer
        self._registry = registry
        self._store = store

    @override
    async def list_visible(self) -> VisiblePages:
        registered = await self._registry.list_newest(limit=MAX_CHECKED_PAGES + 1)
        checked = registered[:MAX_CHECKED_PAGES]
        readable = await self._store.read_live([page.file_id for page in checked])
        return VisiblePages(
            pages=tuple(
                self._visible_page(page, readable[page.file_id])
                for page in checked
                if page.file_id in readable
            ),
            leaves_out_older_pages=len(registered) > len(checked),
        )

    def _visible_page(self, page: RegisteredPage, details: PageDetails) -> VisiblePage:
        is_mine = page.owner_user_id == self._viewer
        return VisiblePage(
            page_id=page.file_id,
            title=details.title,
            modified_time=details.modified_time,
            owner=PageOwner(email=page.owner_email, name=page.owner_name),
            is_mine=is_mine,
            access=details.access if is_mine else None,
        )
