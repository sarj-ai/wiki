from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from datetime import datetime
from http import HTTPMethod, HTTPStatus
from typing import Annotated, Literal, override

import httpx
from loguru import logger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    RootModel,
    SecretStr,
    StringConstraints,
    ValidationError,
)

from app.skills.errors import SkillAwaitingReviewError, SkillsUnavailableError


_API = "https://api.github.com"
_MAX_ARCHIVE_BYTES = 20_000_000
_ARCHIVE_TIMEOUT_SECONDS = 20.0


GitObjectId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Object(_Answer):
    sha: GitObjectId


class _Reference(_Answer):
    object: _Object


class _Commit(_Answer):
    tree: _Object


class _PullRequest(_Answer):
    html_url: HttpUrl


class _HistoryEntry(_Answer):
    committed_date: Annotated[datetime, Field(alias="committedDate")]


class _History(_Answer):
    nodes: tuple[_HistoryEntry, ...]


class _HistoryRepository(_Answer):
    object: Mapping[str, _History]


class _HistoryData(_Answer):
    repository: _HistoryRepository


class _HistoryResponse(_Answer):
    data: _HistoryData


class TreeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    mode: Literal["100644", "100755"]
    type: Literal["blob"] = "blob"
    sha: GitObjectId


class _Body(RootModel[JsonValue]):
    model_config = ConfigDict(frozen=True)


class SkillsRepository(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def head(self) -> str: ...

    @abstractmethod
    async def archive(self, commit: str) -> bytes: ...

    @abstractmethod
    async def last_changes(
        self, commit: str, folders: Sequence[str]
    ) -> Mapping[str, datetime | None]: ...

    @abstractmethod
    async def add_blob(self, content: str) -> str: ...

    @abstractmethod
    async def commit(self, *, parent: str, entries: Sequence[TreeEntry], message: str) -> str: ...

    @abstractmethod
    async def create_branch(self, branch: str, commit: str) -> None: ...

    @abstractmethod
    async def delete_branch(self, branch: str) -> None: ...

    @abstractmethod
    async def open_pull_request(self, *, branch: str, title: str, body: str) -> HttpUrl: ...


class GitHubRepository(SkillsRepository):
    def __init__(self, *, http: httpx.AsyncClient, token: SecretStr, repository: str) -> None:
        self._http = http
        self._token = token
        self._name = repository

    @property
    @override
    def name(self) -> str:
        return self._name

    @override
    async def head(self) -> str:
        return _read(_Reference, await self._call(HTTPMethod.GET, "git/ref/heads/main")).object.sha

    @override
    async def archive(self, commit: str) -> bytes:
        try:
            async with self._http.stream(
                "GET",
                f"{_API}/repos/{self.name}/tarball/{commit}",
                headers=self._headers(),
                follow_redirects=True,
                timeout=_ARCHIVE_TIMEOUT_SECONDS,
            ) as response:
                _require_success(response)
                return await _read_bounded(response)
        except httpx.HTTPError as error:
            raise SkillsUnavailableError from error

    @override
    async def last_changes(
        self, commit: str, folders: Sequence[str]
    ) -> Mapping[str, datetime | None]:
        if not folders:
            return {}
        owner, _, name = self.name.partition("/")
        declared = "".join(f", $p{at}: String!" for at in range(len(folders)))
        selected = " ".join(
            f"f{at}: history(first: 1, path: $p{at}) {{ nodes {{ committedDate }} }}"
            for at in range(len(folders))
        )
        query = (
            f"query($owner: String!, $name: String!, $commit: GitObjectID!{declared}) "
            "{ repository(owner: $owner, name: $name) "
            f"{{ object(oid: $commit) {{ ... on Commit {{ {selected} }} }} }} }}"
        )
        variables: dict[str, JsonValue] = {"owner": owner, "name": name, "commit": commit}
        variables.update({f"p{at}": folder for at, folder in enumerate(folders)})
        response = await self._send(
            HTTPMethod.POST, f"{_API}/graphql", {"query": query, "variables": variables}
        )
        _require_success(response)
        found = _read(_HistoryResponse, response).data.repository.object
        return {
            folder: next(
                (entry.committed_date for entry in found[f"f{at}"].nodes),
                None,
            )
            for at, folder in enumerate(folders)
            if f"f{at}" in found
        }

    @override
    async def add_blob(self, content: str) -> str:
        response = await self._call(
            HTTPMethod.POST, "git/blobs", {"content": content, "encoding": "base64"}
        )
        return _read(_Object, response).sha

    @override
    async def commit(self, *, parent: str, entries: Sequence[TreeEntry], message: str) -> str:
        parent_commit = _read(_Commit, await self._call(HTTPMethod.GET, f"git/commits/{parent}"))
        tree = await self._call(
            HTTPMethod.POST,
            "git/trees",
            {
                "base_tree": parent_commit.tree.sha,
                "tree": [entry.model_dump(mode="json") for entry in entries],
            },
        )
        commit = await self._call(
            HTTPMethod.POST,
            "git/commits",
            {"message": message, "tree": _read(_Object, tree).sha, "parents": [parent]},
        )
        return _read(_Object, commit).sha

    @override
    async def create_branch(self, branch: str, commit: str) -> None:
        response = await self._send(
            HTTPMethod.POST, self._url("git/refs"), {"ref": f"refs/heads/{branch}", "sha": commit}
        )
        if response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY:
            raise SkillAwaitingReviewError
        _require_success(response)

    @override
    async def delete_branch(self, branch: str) -> None:
        await self._call(HTTPMethod.DELETE, f"git/refs/heads/{branch}")

    @override
    async def open_pull_request(self, *, branch: str, title: str, body: str) -> HttpUrl:
        response = await self._call(
            HTTPMethod.POST,
            "pulls",
            {"title": title, "body": body, "head": branch, "base": "main"},
        )
        return _read(_PullRequest, response).html_url

    async def _call(self, method: HTTPMethod, path: str, body: JsonValue = None) -> httpx.Response:
        response = await self._send(method, self._url(path), body)
        _require_success(response)
        return response

    async def _send(self, method: HTTPMethod, url: str, body: JsonValue) -> httpx.Response:
        try:
            return await self._http.request(
                method,
                url,
                headers=self._headers(),
                content=None if body is None else _Body(body).model_dump_json(),
            )
        except httpx.HTTPError as error:
            raise SkillsUnavailableError from error

    def _url(self, path: str) -> str:
        return f"{_API}/repos/{self.name}/{path}"

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "Content-Type": "application/json",
            "User-Agent": "sarj-wiki",
            "X-GitHub-Api-Version": "2022-11-28",
        }


async def _read_bounded(response: httpx.Response) -> bytes:
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content += chunk
        if len(content) > _MAX_ARCHIVE_BYTES:
            logger.error("skills archive is over its size limit")
            raise SkillsUnavailableError
    return bytes(content)


def _require_success(response: httpx.Response) -> None:
    if response.is_success:
        return
    logger.warning(
        "skills repository refused a request status={status}", status=response.status_code
    )
    raise SkillsUnavailableError


def _read[T: BaseModel](model: type[T], response: httpx.Response) -> T:
    try:
        return model.model_validate_json(response.content)
    except ValidationError as error:
        logger.warning("skills repository sent an unexpected answer")
        raise SkillsUnavailableError from error
