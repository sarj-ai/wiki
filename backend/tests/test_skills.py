from __future__ import annotations

import base64
from collections.abc import AsyncGenerator, Mapping
from http import HTTPStatus
import io
import json
import tarfile

from fastapi import FastAPI
import httpx
from pydantic import BaseModel, JsonValue, RootModel, SecretStr
import pytest

from app.auth.dependencies import get_current_user, http_client_dep
from app.config import Settings, settings
from app.main import app
from app.models.user import User
from app.skills.dependencies import skills_service_dep
from app.skills.github import GitHubRepository
from app.skills.schemas import SkillDetails, SkillFile
from app.skills.service import RepositorySkillsService, SnapshotShelf
from app.skills.skill_file import header_field, skill_owner, with_owner


_HEAD = "a" * 40
_TREE = "b" * 40
_NEW = "c" * 40
_SKILL = "---\nname: tidy-notes\ndescription: Tidies notes: titles first.\n---\n\n# Tidy notes\n"
_REPOSITORY: Mapping[str, bytes] = {
    ".claude-plugin/marketplace.json": json.dumps(
        {"name": "sample-skills", "owner": {"name": "Sample"}, "plugins": [{"name": "sarj-core"}]}
    ).encode(),
    "plugins/sarj-core/.claude-plugin/plugin.json": b"{}",
    "plugins/sarj-core/skills/tidy-notes/SKILL.md": _SKILL.encode(),
    "plugins/sarj-core/skills/tidy-notes/cover.webp": b"RIFF\0picture",
    "plugins/sarj-core/skills/tidy-notes/scripts/run.bin": b"\0\1",
    "plugins/sarj-core/skills/no-skill-file/notes.md": b"left out",
}


class _Sent(RootModel[dict[str, JsonValue]]): ...


class _Plugin(BaseModel):
    name: str


class _Marketplace(BaseModel):
    owner: dict[str, str]
    plugins: list[_Plugin]


def _archive(files: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path, content in files.items():
            member = tarfile.TarInfo(f"sample-skills-abc/{path}")
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


class _GitHub:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.failures: dict[str, HTTPStatus] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/repos/sample/skills/")
        if path in self.failures:
            return httpx.Response(self.failures[path])
        match request.method, path:
            case "GET", "git/ref/heads/main":
                return httpx.Response(200, json={"object": {"sha": _HEAD}})
            case "GET", tarball if tarball == f"tarball/{_HEAD}":
                return httpx.Response(200, content=_archive(_REPOSITORY))
            case "GET", commit if commit == f"git/commits/{_HEAD}":
                return httpx.Response(200, json={"tree": {"sha": _TREE}})
            case "POST", "/graphql":
                history = {"nodes": [{"committedDate": "2026-06-30T10:00:00Z"}]}
                return httpx.Response(
                    200, json={"data": {"repository": {"object": {"f0": history}}}}
                )
            case "POST", "pulls":
                return httpx.Response(201, json={"html_url": "https://github.test/pull/1"})
            case "DELETE", _:
                return httpx.Response(204)
            case _:
                return httpx.Response(201, json={"sha": _NEW})

    def sent(self, path: str) -> list[dict[str, JsonValue]]:
        return [
            _Sent.model_validate_json(request.content).root
            for request in self.requests
            if request.method == "POST" and request.url.path.endswith(path)
        ]


@pytest.fixture
def github() -> _GitHub:
    return _GitHub()


@pytest.fixture
async def client(github: _GitHub) -> AsyncGenerator[httpx.AsyncClient]:
    assert isinstance(app, FastAPI)
    async with httpx.AsyncClient(transport=httpx.MockTransport(github)) as upstream:
        service = RepositorySkillsService(
            GitHubRepository(
                http=upstream, token=SecretStr("sample-token"), repository="sample/skills"
            ),
            SnapshotShelf(),
        )
        app.dependency_overrides[skills_service_dep] = lambda: service
        app.dependency_overrides[get_current_user] = lambda: User(
            email="sara@sarj.ai", display_name="Sara"
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            yield http
        app.dependency_overrides.clear()


def _proposal(files: Mapping[str, bytes], team: str = "Core") -> dict[str, JsonValue]:
    return {
        "owner": "Sara",
        "team": team,
        "files": [
            {"path": path, "content": base64.b64encode(content).decode()}
            for path, content in files.items()
        ],
    }


def _new_skill(name: str = "plan-trip") -> bytes:
    return f"---\nname: {name}\ndescription: Plans a trip.\n---\n\nGo.\n".encode()


async def test_the_list_names_each_skill_and_downloads_the_repository_once(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    listed = await client.get("/skills")
    await client.get("/skills")

    assert listed.headers["cache-control"] == "private, no-store"
    assert listed.json() == {
        "repository": "sample/skills",
        "marketplace": "sample-skills",
        "skills": [
            {
                "name": "tidy-notes",
                "description": "Tidies notes: titles first.",
                "owner": None,
                "team": "Core",
                "plugin": "sarj-core",
                "updated_at": "2026-06-30T10:00:00Z",
                "has_cover": True,
                "source_url": (
                    "https://github.com/sample/skills/tree/main/plugins/sarj-core/skills/tidy-notes"
                ),
            }
        ],
    }
    assert sum("tarball" in request.url.path for request in github.requests) == 1


async def test_reading_a_skill_puts_the_main_file_first_and_the_cover_apart(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/skills/tidy-notes")
    read = SkillDetails.model_validate_json(response.content)

    assert (read.cover or "").startswith("data:image/webp;base64,")
    assert read.files == (
        SkillFile(path="SKILL.md", text=_SKILL),
        SkillFile(path="scripts/run.bin", text=None),
    )


async def test_a_missing_skill_is_not_found(client: httpx.AsyncClient) -> None:
    assert (await client.get("/skills/nothing-here")).status_code == HTTPStatus.NOT_FOUND


async def test_a_github_failure_does_not_leak_details(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    github.failures["git/ref/heads/main"] = HTTPStatus.UNAUTHORIZED

    refused = await client.get("/skills")

    assert refused.status_code == HTTPStatus.BAD_GATEWAY
    assert refused.json()["code"] == "skills_unavailable"


async def test_adding_a_skill_opens_a_pull_request(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    added = await client.post(
        "/skills", json=_proposal({"SKILL.md": _new_skill(), "run.sh": b"#!/bin/sh\n"})
    )

    assert added.status_code == HTTPStatus.CREATED
    assert added.json() == {
        "name": "plan-trip",
        "pull_request_url": "https://github.test/pull/1",
    }
    (tree,) = github.sent("git/trees")
    assert tree["base_tree"] == _TREE
    assert tree["tree"] == [
        {
            "path": f"plugins/sarj-core/skills/plan-trip/{path}",
            "mode": mode,
            "type": "blob",
            "sha": _NEW,
        }
        for path, mode in (("SKILL.md", "100644"), ("run.sh", "100755"))
    ]
    blob = github.sent("git/blobs")[0]["content"]
    assert isinstance(blob, str)
    assert skill_owner(base64.b64decode(blob).decode()) == "Sara"
    assert github.sent("git/refs")[0]["ref"] == "refs/heads/skill/plan-trip"
    assert github.sent("pulls")[0]["base"] == "main"


async def test_a_new_team_gets_its_own_plugin(client: httpx.AsyncClient, github: _GitHub) -> None:
    await client.post("/skills", json=_proposal({"SKILL.md": _new_skill()}, team="Customer Care"))

    blobs = [
        base64.b64decode(content).decode()
        for blob in github.sent("git/blobs")
        if isinstance(content := blob["content"], str)
    ]
    marketplace = next(
        _Marketplace.model_validate_json(blob) for blob in blobs if '"plugins"' in blob
    )
    assert [plugin.name for plugin in marketplace.plugins] == [
        "sarj-core",
        "sarj-customer-care",
    ]
    assert marketplace.owner == {"name": "Sample"}


@pytest.mark.parametrize(
    "files",
    [
        {"notes.md": b"no skill file"},
        {"SKILL.md": b"no header"},
        {"SKILL.md": _new_skill("../escape")},
        {"SKILL.md": _new_skill(), "../../README.md": b"x"},
        {"SKILL.md": _new_skill(), "/etc/passwd": b"x"},
        {"SKILL.md": _new_skill(), "a//b": b"x"},
        {"SKILL.md": _new_skill(), ".env": b"x"},
        {"SKILL.md": _new_skill(), "keys/server.PEM": b"x"},
        {"SKILL.md": _new_skill(), "big.txt": b"x" * 600_001},
    ],
)
async def test_an_unsafe_or_incomplete_folder_is_refused_before_github(
    client: httpx.AsyncClient, github: _GitHub, files: dict[str, bytes]
) -> None:
    refused = await client.post("/skills", json=_proposal(files))

    assert refused.status_code == HTTPStatus.BAD_REQUEST
    assert not github.requests


async def test_a_shared_name_cannot_be_added_again(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    refused = await client.post("/skills", json=_proposal({"SKILL.md": _new_skill("tidy-notes")}))

    assert refused.json()["code"] == "skill_exists"
    assert not github.sent("git/blobs")


async def test_a_name_waiting_for_review_cannot_be_added_again(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    github.failures["git/refs"] = HTTPStatus.UNPROCESSABLE_ENTITY

    refused = await client.post("/skills", json=_proposal({"SKILL.md": _new_skill()}))

    assert refused.json()["code"] == "skill_awaiting_review"


async def test_a_failed_pull_request_frees_the_name(
    client: httpx.AsyncClient, github: _GitHub
) -> None:
    github.failures["pulls"] = HTTPStatus.INTERNAL_SERVER_ERROR

    failed = await client.post("/skills", json=_proposal({"SKILL.md": _new_skill()}))

    assert failed.status_code == HTTPStatus.BAD_GATEWAY
    assert github.requests[-1].method == "DELETE"
    assert github.requests[-1].url.path.endswith("git/refs/heads/skill/plan-trip")


@pytest.mark.parametrize("path", ["/skills", "/skills/tidy-notes"])
async def test_signed_out_people_see_nothing(path: str) -> None:
    app.dependency_overrides[http_client_dep] = lambda: None
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            assert (await http.get(path)).status_code == HTTPStatus.UNAUTHORIZED
    finally:
        app.dependency_overrides.clear()


async def test_without_a_token_the_page_says_so() -> None:
    app.dependency_overrides[get_current_user] = lambda: User(email="sara@sarj.ai")
    app.dependency_overrides[http_client_dep] = lambda: None
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            refused = await http.get("/skills")
    finally:
        app.dependency_overrides.clear()

    assert refused.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert refused.json()["code"] == "skills_not_connected"


def test_an_owner_replaces_only_the_previous_owner() -> None:
    text = "---\nname: a\nmetadata:\n  owner: Old\n  version: 2\ndescription: >\n  Long\n  text\n---\nBody\n"

    changed = with_owner(text, 'New "One"')

    assert changed is not None
    assert skill_owner(changed) == 'New "One"'
    assert "  version: 2" in changed
    assert header_field(changed, "description") == "Long text"
    assert changed.endswith("---\nBody\n")


def test_the_repository_and_token_come_from_the_environment() -> None:
    configured = Settings.model_validate(
        settings.model_dump() | {"SKILLS": {"REPOSITORY": "sample/skills", "GITHUB_TOKEN": "t"}}
    )

    assert configured.SKILLS.REPOSITORY == "sample/skills"
    assert settings.SKILLS.GITHUB_TOKEN is None
