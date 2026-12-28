from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import override
import uuid

from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.server.auth import AuthProvider
from pydantic import JsonValue
import pytest

from app.identifiers import FileId, TaskId, UploadId, UserId
from app.mcp.context import McpApplicationContext, ValidatedMcpPrincipal
from app.mcp.schemas import ListArtifactsResponse, McpCapability, PublishedArtifactResponse
from app.mcp.server import create_mcp_server
from app.pages.errors import PageNotFoundError
from app.pages.schemas import NamedAudience, PageAccess, PageAudience, PageDetails
from app.pages.service import OwnedPages
from app.tasks.queue import TaskEnqueuer
from tests.support import dependency


_UPLOAD = str(uuid.uuid7())
_CALLS: list[tuple[str, dict[str, JsonValue]]] = [
    ("wiki_create_artifact_upload", {}),
    ("wiki_publish_artifact", {"upload_id": _UPLOAD, "title": "Plan"}),
    ("wiki_update_artifact", {"artifact_id": "artifact-1", "upload_id": _UPLOAD}),
    ("wiki_set_artifact_audience", {"artifact_id": "artifact-1", "audience": {"kind": "only_me"}}),
    ("wiki_list_my_artifacts", {}),
    ("wiki_delete_artifact", {"artifact_id": "artifact-1"}),
]


class _NoQueue(TaskEnqueuer):
    @override
    async def enqueue_smart_create(self, task_id: TaskId) -> None:
        raise AssertionError(task_id)


class _Pages:
    def __init__(self) -> None:
        self.audiences: list[PageAudience] = []
        self.owned: list[PageDetails] = []

    async def publish(self, _upload_id: UploadId, *, title: str) -> PageDetails:
        return _details("artifact-1", title=title)

    async def set_audience(self, page_id: FileId, audience: PageAudience) -> PageDetails:
        self.audiences.append(audience)
        return _details(page_id)

    async def list_owned(self, *, after: FileId | None) -> OwnedPages:
        ids = [page.page_id for page in self.owned]
        start = 0 if after is None else ids.index(after) + 1
        return OwnedPages(pages=tuple(self.owned[start:]), next_cursor=None)

    async def move_to_trash(self, _page_id: FileId) -> PageDetails:
        raise PageNotFoundError


def _details(page_id: str, *, title: str = "Plan", readers: int = 0) -> PageDetails:
    people = [{"email": f"reader-{number}@sarj.ai", "role": "view"} for number in range(readers)]
    return PageDetails.model_validate(
        {"page_id": page_id, "title": title, "modified_time": None, "access": {"people": people}}
    )


def _client(pages: _Pages, *capabilities: McpCapability) -> Client[FastMCPTransport]:
    @asynccontextmanager
    async def contexts() -> AsyncGenerator[McpApplicationContext]:
        yield dependency(
            SimpleNamespace(
                principal=ValidatedMcpPrincipal(UserId(uuid.uuid7()), 1, frozenset(capabilities)),
                pages=pages,
            )
        )

    return Client(
        create_mcp_server(auth=AuthProvider(), context_factory=contexts, enqueuer=_NoQueue())
    )


@pytest.mark.parametrize(("tool", "request_body"), _CALLS)
@pytest.mark.parametrize(
    "capabilities",
    [(McpCapability.READ, McpCapability.TRANSFORM), (McpCapability.PUBLISH,)],
    ids=["no-publish", "publish-without-read"],
)
async def test_artifact_tools_need_the_publish_approval(
    tool: str, request_body: dict[str, JsonValue], capabilities: tuple[McpCapability, ...]
) -> None:
    pages = _Pages()
    async with _client(pages, *capabilities) as client:
        result = await client.call_tool(tool, {"request": request_body}, raise_on_error=False)
    assert result.is_error
    assert "authorization required" in str(result.content)
    assert pages.audiences == []


async def test_publish_returns_the_wiki_link_and_who_has_access() -> None:
    async with _client(_Pages(), McpCapability.READ, McpCapability.PUBLISH) as client:
        result = await client.call_tool(
            "wiki_publish_artifact", {"request": {"upload_id": _UPLOAD, "title": "Plan"}}
        )
    artifact = PublishedArtifactResponse.model_validate(result.structured_content).artifact
    assert artifact.wiki_url.endswith("/d/artifact-1")
    assert artifact.access == PageAccess()


async def test_audience_outside_the_organization_never_reaches_the_service() -> None:
    pages = _Pages()
    async with _client(pages, McpCapability.READ, McpCapability.PUBLISH) as client:
        for people, accepted in ((["outsider@example.com"], False), (["reader@sarj.ai"], True)):
            result = await client.call_tool(
                "wiki_set_artifact_audience",
                {
                    "request": {
                        "artifact_id": "artifact-1",
                        "audience": {"kind": "named", "people": people},
                    }
                },
                raise_on_error=False,
            )
            assert result.is_error is not accepted
            assert "outsider" not in str(result.content)
    assert pages.audiences == [NamedAudience(kind="named", people=("reader@sarj.ai",))]


async def test_artifact_errors_tell_the_agent_what_to_do() -> None:
    async with _client(_Pages(), McpCapability.READ, McpCapability.PUBLISH) as client:
        result = await client.call_tool(
            "wiki_delete_artifact", {"request": {"artifact_id": "artifact-1"}}, raise_on_error=False
        )
    assert result.is_error
    assert PageNotFoundError.message in str(result.content)


async def test_lists_over_the_response_budget_continue_without_gaps() -> None:
    pages = _Pages()
    pages.owned = [_details(f"artifact-{number}", readers=100) for number in range(50)]
    listed: list[str] = []
    request: dict[str, str] = {}
    async with _client(pages, McpCapability.READ, McpCapability.PUBLISH) as client:
        for _ in range(len(pages.owned)):
            result = await client.call_tool("wiki_list_my_artifacts", {"request": request})
            batch = ListArtifactsResponse.model_validate(result.structured_content)
            assert batch.artifacts
            listed += [artifact.artifact_id for artifact in batch.artifacts]
            if batch.next_cursor is None:
                break
            request = {"cursor": batch.next_cursor}
    assert request
    assert listed == [page.page_id for page in pages.owned]
