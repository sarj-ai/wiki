from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Response, status

from app.identifiers import FileId
from app.openapi import authentication_responses
from app.pages.dependencies import page_directory_dep, pages_service_dep
from app.pages.directory import PageDirectory
from app.pages.schemas import PageAudience, PageDetails, VisiblePages
from app.pages.service import PagesService
from app.performance import provider_retry_budget


_NEVER_CACHED = "private, no-store"
_REPLACE_FULL_AUDIENCE_BUDGET = timedelta(seconds=90)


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

        @router.put(
            "/{page_id}/audience",
            status_code=status.HTTP_200_OK,
            operation_id="set_page_audience",
            response_model=PageDetails,
        )
        async def set_page_audience(
            page_id: Annotated[FileId, Path(min_length=1)],
            audience: Annotated[PageAudience, Body()],
            pages: Annotated[PagesService, Depends(pages_service_dep)],
        ) -> PageDetails:
            with provider_retry_budget(_REPLACE_FULL_AUDIENCE_BUDGET, independent_execution=True):
                return await pages.set_audience(page_id, audience)

        return router
