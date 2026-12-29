from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from http import HTTPStatus
import uuid

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
import pytest

from app.auth.dependencies import get_current_user
from app.identifiers import FileId
from app.main import app
from app.pages.dependencies import pages_service_dep
from app.pages.errors import (
    PageAudienceIncompleteError,
    PageError,
    PageNotFoundError,
    PageSharingRejectedError,
    PageSharingUnmanagedError,
)
from app.pages.schemas import PageAccess, PageAudience, PageDetails
from app.performance import provider_retry_remaining_seconds


@dataclass
class _Pages:
    failure: PageError | None = None
    changes: list[object] = field(default_factory=list)
    seconds_to_share: float | None = None

    async def read(self, page_id: FileId) -> PageDetails:
        self.changes.append("read")
        return _details(page_id)

    async def set_audience(self, page_id: FileId, audience: PageAudience) -> PageDetails:
        if self.failure is not None:
            raise self.failure
        self.seconds_to_share = provider_retry_remaining_seconds()
        self.changes.append(audience.model_dump(exclude_defaults=True))
        return _details(page_id)


def _details(page_id: FileId) -> PageDetails:
    return PageDetails(page_id=page_id, title="Plan", modified_time=None, access=PageAccess())


@pytest.fixture
def pages() -> _Pages:
    return _Pages()


@pytest.fixture
async def client(pages: _Pages) -> AsyncGenerator[AsyncClient]:
    assert isinstance(app, FastAPI)
    app.dependency_overrides[pages_service_dep] = lambda: pages
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def test_replacing_a_full_audience_gets_longer_than_a_normal_request(
    client: AsyncClient, pages: _Pages
) -> None:
    await client.put("/pages/plan/audience", json={"kind": "only_me"})

    assert pages.seconds_to_share == pytest.approx(90, abs=5)


async def test_the_owner_reads_and_shares(client: AsyncClient, pages: _Pages) -> None:
    read = await client.get("/pages/plan")
    shared = await client.put(
        "/pages/plan/audience", json={"kind": "named", "people": ["Sara@sarj.ai"]}
    )

    assert read.headers["cache-control"] == "private, no-store"
    assert shared.json()["title"] == "Plan"
    assert pages.changes == ["read", {"kind": "named", "people": ("sara@sarj.ai",)}]


@pytest.mark.parametrize(
    "audience",
    [
        {"kind": "named", "people": ["sara@example.com"]},
        {"kind": "public"},
        {"kind": "only_me", "people": ["sara@sarj.ai"]},
    ],
)
async def test_an_audience_outside_the_organization_is_refused(
    client: AsyncClient, pages: _Pages, audience: dict[str, object]
) -> None:
    response = await client.put("/pages/plan/audience", json=audience)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert pages.changes == []


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (PageNotFoundError(), HTTPStatus.NOT_FOUND),
        (PageSharingRejectedError(), HTTPStatus.BAD_REQUEST),
        (PageSharingUnmanagedError(), HTTPStatus.CONFLICT),
        (PageAudienceIncompleteError(), HTTPStatus.BAD_GATEWAY),
    ],
)
async def test_each_failure_has_its_own_status(
    client: AsyncClient, pages: _Pages, failure: PageError, status: HTTPStatus
) -> None:
    pages.failure = failure

    response = await client.put("/pages/plan/audience", json={"kind": "only_me"})

    assert response.status_code == status
    assert response.json() == {"code": failure.code, "detail": failure.message}


def _refuse() -> None:
    raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED)


async def test_reading_and_sharing_require_a_signed_in_user(client: AsyncClient) -> None:
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_user] = _refuse
    page = f"/pages/{uuid.uuid7().hex}"

    statuses = [
        (await client.get(page)).status_code,
        (await client.put(f"{page}/audience", json={"kind": "only_me"})).status_code,
    ]

    assert statuses == [HTTPStatus.UNAUTHORIZED] * 2
