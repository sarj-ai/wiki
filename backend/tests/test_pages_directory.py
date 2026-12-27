from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import override
import uuid

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
import pytest

from app.auth.dependencies import get_current_user
from app.files.errors import DriveUpstreamError
from app.identifiers import FileId, UserId
from app.main import app
from app.pages.dependencies import page_directory_dep
from app.pages.directory import MAX_CHECKED_PAGES, DrivePageDirectory
from app.pages.drive import GooglePageStore
from app.pages.registry import PostgresPageRegistry, RegisteredPage
from app.pages.schemas import PageAccess, PageDetails, PageRole


_VIEWER, _COLLEAGUE = UserId(uuid.uuid7()), UserId(uuid.uuid7())
_ORGANIZATION = PageAccess(organization=PageRole.COMMENT)


@dataclass
class _Registry(PostgresPageRegistry):
    pages: Sequence[RegisteredPage]

    @override
    async def list_newest(self, *, limit: int) -> list[RegisteredPage]:
        return list(self.pages[:limit])


@dataclass
class _Store(GooglePageStore):
    readable: Sequence[str] = ()
    failure: Exception | None = None

    @override
    async def read_live(self, file_ids: Sequence[FileId]) -> dict[FileId, PageDetails]:
        if self.failure is not None:
            raise self.failure
        return {
            file_id: PageDetails(
                page_id=file_id, title=file_id, modified_time=None, access=_ORGANIZATION
            )
            for file_id in file_ids
            if file_id in self.readable
        }


def _registered(file_id: FileId, owner: UserId) -> RegisteredPage:
    return RegisteredPage(
        file_id=file_id, owner_user_id=owner, owner_email="a@example.test", owner_name="A"
    )


def _directory(pages: Sequence[RegisteredPage], store: _Store) -> DrivePageDirectory:
    return DrivePageDirectory(
        viewer=_VIEWER,
        registry=_Registry(pages),
        store=store,
    )


async def test_pages_the_viewer_cannot_read_are_left_out() -> None:
    registered = [_registered(FileId(name), _COLLEAGUE) for name in ("new", "private", "old")]

    listed = await _directory(registered, _Store(["old", "new"])).list_visible()

    assert [page.page_id for page in listed.pages] == ["new", "old"]
    assert not listed.leaves_out_older_pages


async def test_only_the_publisher_is_told_who_can_open_a_page() -> None:
    registered = [_registered(FileId("mine"), _VIEWER), _registered(FileId("theirs"), _COLLEAGUE)]

    listed = await _directory(registered, _Store(["mine", "theirs"])).list_visible()

    assert [(page.is_mine, page.access) for page in listed.pages] == [
        (True, _ORGANIZATION),
        (False, None),
    ]


async def test_a_list_cut_at_the_limit_says_so() -> None:
    registered = [
        _registered(FileId(f"p{number}"), _COLLEAGUE) for number in range(MAX_CHECKED_PAGES + 1)
    ]

    listed = await _directory(registered, _Store(["p0", f"p{MAX_CHECKED_PAGES}"])).list_visible()

    assert [page.page_id for page in listed.pages] == ["p0"]
    assert listed.leaves_out_older_pages


def _refuse() -> None:
    raise HTTPException(status_code=401)


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient]:
    assert isinstance(app, FastAPI)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def test_listing_requires_a_signed_in_user(client: AsyncClient) -> None:
    app.dependency_overrides[get_current_user] = _refuse

    assert (await client.get("/pages")).status_code == 401


async def test_listing_is_never_cached(client: AsyncClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: None
    app.dependency_overrides[page_directory_dep] = lambda: _directory(
        [_registered(FileId("theirs"), _COLLEAGUE)], _Store(["theirs"])
    )

    response = await client.get("/pages")

    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["pages"][0]["access"] is None


async def test_google_failure_is_an_error_instead_of_a_shorter_list(client: AsyncClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: None
    app.dependency_overrides[page_directory_dep] = lambda: _directory(
        [_registered(FileId("theirs"), _COLLEAGUE)], _Store(failure=DriveUpstreamError(503))
    )

    assert (await client.get("/pages")).status_code == 502
