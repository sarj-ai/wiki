from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Response, status

from app.identifiers import FileId
from app.openapi import authentication_responses
from app.pages.dependencies import page_directory_dep, pages_service_dep
from app.pages.directory import PageDirectory
from app.pages.schemas import PageDetails, PageSharing, SharingChanges, VisiblePages
from app.pages.service import PagesService
from app.performance import provider_retry_budget


_NEVER_CACHED = "private, no-store"
_SHARING_CHANGES_BUDGET = timedelta(seconds=90)


class PagesRouter:
    @staticmethod
    def build() -> APIRouter:
        router = APIRouter(prefix="/pages", tags=["pages"], responses=authentication_responses())

        @router.get(
            "",
            status_code=status.HTTP_200_OK,
            operation_id="list_visible_pages",
            response_model=VisiblePages,
        )
        async def list_visible_pages(
            directory: Annotated[PageDirectory, Depends(page_directory_dep)],
            response: Response,
        ) -> VisiblePages:
            response.headers["Cache-Control"] = _NEVER_CACHED
            return await directory.list_visible()

        @router.get(
            "/{page_id}",
            status_code=status.HTTP_200_OK,
            operation_id="read_own_page",
            response_model=PageDetails,
        )
        async def read_own_page(
            page_id: Annotated[FileId, Path(min_length=1)],
            pages: Annotated[PagesService, Depends(pages_service_dep)],
            response: Response,
        ) -> PageDetails:
            response.headers["Cache-Control"] = _NEVER_CACHED
            return await pages.read(page_id)

        @router.get(
            "/{page_id}/access",
            status_code=status.HTTP_200_OK,
            operation_id="read_page_sharing",
            response_model=PageSharing,
        )
        async def read_page_sharing(
            page_id: Annotated[FileId, Path(min_length=1)],
            pages: Annotated[PagesService, Depends(pages_service_dep)],
            response: Response,
        ) -> PageSharing:
            response.headers["Cache-Control"] = _NEVER_CACHED
            return await pages.read_sharing(page_id)

        @router.patch(
            "/{page_id}/access",
            status_code=status.HTTP_200_OK,
            operation_id="change_page_sharing",
            response_model=PageSharing,
        )
        async def change_page_sharing(
            page_id: Annotated[FileId, Path(min_length=1)],
            changes: Annotated[SharingChanges, Body()],
            pages: Annotated[PagesService, Depends(pages_service_dep)],
        ) -> PageSharing:
            with provider_retry_budget(_SHARING_CHANGES_BUDGET, independent_execution=True):
                return await pages.change_sharing(page_id, changes)

        return router
