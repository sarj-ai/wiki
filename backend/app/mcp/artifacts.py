from urllib.parse import quote

from app.config import settings
from app.mcp.context import McpApplicationContext
from app.mcp.schemas import (
    MAX_DRIVE_NAME_CHARACTERS,
    MAX_RESPONSE_BYTES,
    ArtifactAudienceInput,
    ArtifactUploadInput,
    ArtifactUploadResponse,
    DeleteArtifactInput,
    DeleteArtifactResponse,
    ListArtifactsInput,
    ListArtifactsResponse,
    McpCapability,
    PublishArtifactInput,
    PublishedArtifactResponse,
    PublishedArtifactView,
    UpdateArtifactInput,
)
from app.pages.schemas import PageDetails
from app.pages.service import PagesService


_RESPONSE_ENVELOPE_BYTES = 1024


async def create_artifact_upload(
    _request: ArtifactUploadInput, *, context: McpApplicationContext
) -> ArtifactUploadResponse:
    return ArtifactUploadResponse(upload=await _authorized_pages(context).sign_upload())


async def publish_artifact(
    request: PublishArtifactInput, *, context: McpApplicationContext
) -> PublishedArtifactResponse:
    return PublishedArtifactResponse(
        artifact=_view(
            await _authorized_pages(context).publish(request.upload_id, title=request.title)
        )
    )


async def update_artifact(
    request: UpdateArtifactInput, *, context: McpApplicationContext
) -> PublishedArtifactResponse:
    return PublishedArtifactResponse(
        artifact=_view(
            await _authorized_pages(context).replace_content(
                request.artifact_id, request.upload_id, title=request.title
            )
        )
    )


async def set_artifact_audience(
    request: ArtifactAudienceInput, *, context: McpApplicationContext
) -> PublishedArtifactResponse:
    return PublishedArtifactResponse(
        artifact=_view(
            await _authorized_pages(context).set_audience(request.artifact_id, request.audience)
        )
    )


async def list_my_artifacts(
    request: ListArtifactsInput, *, context: McpApplicationContext
) -> ListArtifactsResponse:
    owned = await _authorized_pages(context).list_owned(after=request.cursor)
    next_cursor = owned.next_cursor
    views: list[PublishedArtifactView] = []
    used_bytes = _RESPONSE_ENVELOPE_BYTES
    for page in owned.pages:
        view = _view(page)
        used_bytes += len(view.model_dump_json().encode("utf-8")) + 1
        if views and used_bytes > MAX_RESPONSE_BYTES:
            next_cursor = views[-1].artifact_id
            break
        views.append(view)
    return ListArtifactsResponse(artifacts=tuple(views), next_cursor=next_cursor)


async def delete_artifact(
    request: DeleteArtifactInput, *, context: McpApplicationContext
) -> DeleteArtifactResponse:
    page = await _authorized_pages(context).move_to_trash(request.artifact_id)
    return DeleteArtifactResponse(
        deleted_artifact_id=page.page_id, title=page.title[:MAX_DRIVE_NAME_CHARACTERS]
    )


def _authorized_pages(context: McpApplicationContext) -> PagesService:
    context.principal.require(McpCapability.READ)
    context.principal.require(McpCapability.PUBLISH)
    return context.pages


def _view(page: PageDetails) -> PublishedArtifactView:
    return PublishedArtifactView(
        artifact_id=page.page_id,
        title=page.title[:MAX_DRIVE_NAME_CHARACTERS],
        wiki_url=f"{settings.frontend_origin}/d/{quote(page.page_id, safe='')}",
        modified_time=page.modified_time,
        access=page.access,
    )
