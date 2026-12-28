from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.openapi import authentication_responses
from app.pages.dependencies import page_directory_dep
from app.pages.directory import PageDirectory
from app.pages.schemas import VisiblePages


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
            response.headers["Cache-Control"] = "private, no-store"
            return await directory.list_visible()

        return router
