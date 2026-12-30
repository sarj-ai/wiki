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
    PageSharingChangedError,
    PageSharingRejectedError,
    PageSharingUnmanagedError,
)
from app.pages.schemas import PageAccess, PageDetails, PageSharing, SharingChanges
from app.performance import provider_retry_remaining_seconds


@dataclass
class _Pages:
    failure: PageError | None = None
    changes: list[object] = field(default_factory=list)
    seconds_to_share: float | None = None

    async def read(self, page_id: FileId) -> PageDetails:
        self.changes.append("read")
        return PageDetails(page_id=page_id, title="Plan", modified_time=None, access=PageAccess())

    async def read_sharing(self, page_id: FileId) -> PageSharing:
        self.changes.append(f"read sharing of {page_id}")
        return PageSharing()

    async def change_sharing(self, page_id: FileId, changes: SharingChanges) -> PageSharing:
        if self.failure is not None:
            raise self.failure
        self.seconds_to_share = provider_retry_remaining_seconds()
        self.changes.append((page_id, changes.model_dump(exclude_defaults=True)))
        return PageSharing()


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


async def test_many_sharing_changes_get_longer_than_a_normal_request(
    client: AsyncClient, pages: _Pages
) -> None:
    await client.patch("/pages/plan/access", json={"remove": ["p1"]})

    assert pages.seconds_to_share == pytest.approx(90, abs=5)


async def test_the_owner_reads_and_shares(client: AsyncClient, pages: _Pages) -> None:
    read = await client.get("/pages/plan")
    sharing = await client.get("/pages/plan/access")
    shared = await client.patch(
        "/pages/plan/access", json={"add": [{"email": "Sara@sarj.ai", "role": "edit"}]}
    )

    assert read.headers["cache-control"] == "private, no-store"
    assert sharing.headers["cache-control"] == "private, no-store"
    assert shared.json() == {
        "can_be_changed": True,
        "owner": None,
        "people_and_groups": [],
        "organization": None,
        "opened_outside": [],
    }
    assert pages.changes == [
        "read",
        "read sharing of plan",
        ("plan", {"add": ({"email": "sara@sarj.ai", "role": "edit"},)}),
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"add": [{"email": "sara@example.com", "role": "view"}]},
        {"add": [{"email": "sara@sarj.ai", "role": "owner"}]},
        {"add": [{"email": "sara@sarj.ai", "role": role} for role in ("view", "edit")]},
        {"add": [{"email": f"p{number}@sarj.ai", "role": "view"} for number in range(21)]},
        {"open_to_anyone": "view"},
    ],
    ids=["outside", "owner", "twice", "too-many", "public"],
)
async def test_sharing_the_wiki_does_not_offer_is_refused(
    client: AsyncClient, pages: _Pages, changes: dict[str, object]
) -> None:
    response = await client.patch("/pages/plan/access", json=changes)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert pages.changes == []


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (PageNotFoundError(), HTTPStatus.NOT_FOUND),
        (PageSharingRejectedError(), HTTPStatus.BAD_REQUEST),
        (PageSharingUnmanagedError(), HTTPStatus.CONFLICT),
        (PageSharingChangedError(), HTTPStatus.PRECONDITION_FAILED),
        (PageAudienceIncompleteError(), HTTPStatus.BAD_GATEWAY),
    ],
)
async def test_each_failure_has_its_own_status(
    client: AsyncClient, pages: _Pages, failure: PageError, status: HTTPStatus
) -> None:
    pages.failure = failure

    response = await client.patch("/pages/plan/access", json={"remove": ["p1"]})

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
        (await client.get(f"{page}/access")).status_code,
        (await client.patch(f"{page}/access", json={"remove": ["p1"]})).status_code,
    ]

    assert statuses == [HTTPStatus.UNAUTHORIZED] * 3
