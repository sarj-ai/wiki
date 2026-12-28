from urllib.parse import quote

from app.config import settings
from app.mcp.context import McpApplicationContext
from app.mcp.schemas import (
    MAX_DRIVE_NAME_CHARACTERS,
    MAX_RESPONSE_BYTES,
    DeletePageInput,
    DeletePageResponse,
    ListPagesInput,
    ListPagesResponse,
    McpCapability,
    PageAudienceInput,
    PageUploadInput,
    PageUploadResponse,
    PublishedPageResponse,
    PublishedPageView,
    PublishPageInput,
    UpdatePageInput,
)
from app.pages.schemas import PageDetails
from app.pages.service import PagesService


_RESPONSE_ENVELOPE_BYTES = 1024


async def create_page_upload(
    _request: PageUploadInput, *, context: McpApplicationContext
) -> PageUploadResponse:
    return PageUploadResponse(upload=await _authorized_pages(context).sign_upload())


async def publish_page(
    request: PublishPageInput, *, context: McpApplicationContext
) -> PublishedPageResponse:
    return PublishedPageResponse(
        page=_view(await _authorized_pages(context).publish(request.upload_id, title=request.title))
    )


async def update_page(
    request: UpdatePageInput, *, context: McpApplicationContext
) -> PublishedPageResponse:
    return PublishedPageResponse(
        page=_view(
            await _authorized_pages(context).replace_content(
                request.page_id, request.upload_id, title=request.title
            )
        )
    )


async def set_page_audience(
    request: PageAudienceInput, *, context: McpApplicationContext
) -> PublishedPageResponse:
    return PublishedPageResponse(
        page=_view(await _authorized_pages(context).set_audience(request.page_id, request.audience))
    )


async def list_my_pages(
    request: ListPagesInput, *, context: McpApplicationContext
) -> ListPagesResponse:
    owned = await _authorized_pages(context).list_owned(after=request.cursor)
    next_cursor = owned.next_cursor
    views: list[PublishedPageView] = []
    used_bytes = _RESPONSE_ENVELOPE_BYTES
    for page in owned.pages:
        view = _view(page)
        used_bytes += len(view.model_dump_json().encode("utf-8")) + 1
        if views and used_bytes > MAX_RESPONSE_BYTES:
            next_cursor = views[-1].page_id
            break
        views.append(view)
    return ListPagesResponse(pages=tuple(views), next_cursor=next_cursor)


async def delete_page(
    request: DeletePageInput, *, context: McpApplicationContext
) -> DeletePageResponse:
    page = await _authorized_pages(context).move_to_trash(request.page_id)
    return DeletePageResponse(
        deleted_page_id=page.page_id, title=page.title[:MAX_DRIVE_NAME_CHARACTERS]
    )


def _authorized_pages(context: McpApplicationContext) -> PagesService:
    context.principal.require(McpCapability.READ)
    context.principal.require(McpCapability.PUBLISH)
    return context.pages


def _view(page: PageDetails) -> PublishedPageView:
    return PublishedPageView(
        page_id=page.page_id,
        title=page.title[:MAX_DRIVE_NAME_CHARACTERS],
        wiki_url=f"{settings.frontend_origin}/d/{quote(page.page_id, safe='')}",
        modified_time=page.modified_time,
        access=page.access,
    )
