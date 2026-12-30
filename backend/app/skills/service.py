from abc import ABC, abstractmethod
import asyncio
import base64
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
import json
from pathlib import PurePosixPath
import re
import tarfile
import time
from typing import Final, override

from loguru import logger
from pydantic import BaseModel, ConfigDict, HttpUrl, JsonValue, RootModel, ValidationError

from app.sidebar.singleflight import Singleflight
from app.skills.errors import (
    SkillError,
    SkillExistsError,
    SkillInvalidError,
    SkillNotFoundError,
    SkillsUnavailableError,
)
from app.skills.github import SkillsRepository, TreeEntry
from app.skills.schemas import (
    MAX_SKILL_BYTES,
    ProposedSkill,
    SkillCatalog,
    SkillDetails,
    SkillFile,
    SkillName,
    SkillProposal,
    SkillSummary,
)
from app.skills.skill_file import header_field, skill_owner, with_owner
from app.skills.snapshot import (
    MARKETPLACE_PATH,
    SKILL_FILE,
    Snapshot,
    StoredSkill,
    as_text,
    plugin_of,
    read_archive,
    team_of,
)


_CHECK_EVERY = timedelta(minutes=1)
_COVER_TYPES: Final[Mapping[str, str]] = {
    "cover.webp": "image/webp",
    "cover.png": "image/png",
    "cover.jpg": "image/jpeg",
}
_MAX_COVER_BYTES = 200_000
_PRIVATE_FILE = re.compile(r"\..*|node_modules|.*\.(?:pem|key|p12)", re.IGNORECASE)
_SAFE_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9 _.()+-]*")


class _Name(RootModel[SkillName]):
    model_config = ConfigDict(frozen=True)


class _Marketplace(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    name: str
    plugins: tuple[Mapping[str, JsonValue], ...]


@dataclass(slots=True)
class SnapshotShelf:
    snapshot: Snapshot | None = None
    checked_at: float = 0.0

    def fresh(self) -> Snapshot | None:
        if time.monotonic() - self.checked_at > _CHECK_EVERY.total_seconds():
            return None
        return self.snapshot


_SHELF = SnapshotShelf()
_loads = Singleflight[Snapshot]()


class SkillsService(ABC):
    @abstractmethod
    async def catalog(self) -> SkillCatalog: ...

    @abstractmethod
    async def read(self, name: str) -> SkillDetails: ...

    @abstractmethod
    async def propose(self, proposal: SkillProposal, *, requested_by: str) -> ProposedSkill: ...


class RepositorySkillsService(SkillsService):
    def __init__(self, repository: SkillsRepository, shelf: SnapshotShelf = _SHELF) -> None:
        self._repository = repository
        self._shelf = shelf

    @override
    async def catalog(self) -> SkillCatalog:
        snapshot = await self._snapshot()
        return SkillCatalog(
            repository=self._repository.name,
            marketplace=_marketplace(snapshot).name,
            skills=tuple(
                self._summary(skill)
                for skill in sorted(snapshot.skills.values(), key=lambda item: item.name)
            ),
        )

    @override
    async def read(self, name: str) -> SkillDetails:
        skill = (await self._snapshot()).skills.get(name)
        if skill is None:
            raise SkillNotFoundError
        cover = _cover(skill.files)
        paths = sorted(
            (path for path in skill.files if path != cover),
            key=lambda path: (path != SKILL_FILE, path),
        )
        return SkillDetails(
            name=skill.name,
            cover=None if cover is None else _data_url(cover, skill.files[cover]),
            files=tuple(SkillFile(path=path, text=as_text(skill.files[path])) for path in paths),
        )

    @override
    async def propose(self, proposal: SkillProposal, *, requested_by: str) -> ProposedSkill:
        files = _checked_files(proposal)
        if (text := as_text(files[SKILL_FILE])) is None:
            raise SkillInvalidError
        name = _checked_name(text)
        if (owned := with_owner(text, proposal.owner)) is None:
            raise SkillInvalidError
        files[SKILL_FILE] = owned.encode()
        snapshot = await self._load()
        if name in snapshot.skills:
            raise SkillExistsError

        plugin = plugin_of(proposal.team)
        folder = f"plugins/{plugin}/skills/{name}"
        additions = {f"{folder}/{path}": content for path, content in files.items()}
        if plugin not in snapshot.plugins:
            additions |= _new_plugin(snapshot, plugin, team_of(plugin))
        entries = [
            TreeEntry(
                path=path,
                mode="100755" if content.startswith(b"#!") else "100644",
                sha=await self._repository.add_blob(base64.b64encode(content).decode()),
            )
            for path, content in additions.items()
        ]
        commit = await self._repository.commit(
            parent=snapshot.commit, entries=entries, message=f"Add {name} skill"
        )
        branch = f"skill/{name}"
        await self._repository.create_branch(branch, commit)
        try:
            url = await self._repository.open_pull_request(
                branch=branch,
                title=f"Add {name} skill",
                body=(
                    f"Team: {team_of(plugin)}\nOwner: {proposal.owner}\n\n"
                    f"Added from the Wiki by {requested_by}. "
                    "It appears on the Skills page once this is merged."
                ),
            )
        except SkillError:
            await self._repository.delete_branch(branch)
            raise
        return ProposedSkill(name=name, pull_request_url=url)

    async def _snapshot(self) -> Snapshot:
        return self._shelf.fresh() or await _loads.do(self._repository.name, self._load)

    async def _load(self) -> Snapshot:
        commit = await self._repository.head()
        held = self._shelf.snapshot
        if held is None or held.commit != commit:
            held = await self._download(commit)
        self._shelf.snapshot = held
        self._shelf.checked_at = time.monotonic()
        return held

    async def _download(self, commit: str) -> Snapshot:
        archive = await self._repository.archive(commit)
        try:
            snapshot = await asyncio.to_thread(read_archive, commit, archive)
        except (tarfile.TarError, OSError, EOFError) as error:
            logger.error("skills archive could not be read")
            raise SkillsUnavailableError from error
        if snapshot is None:
            logger.error("skills archive is over its size limit")
            raise SkillsUnavailableError
        changes = await self._repository.last_changes(
            commit, [skill.folder for skill in snapshot.skills.values()]
        )
        return replace(
            snapshot,
            skills={
                name: replace(skill, updated_at=changes.get(skill.folder))
                for name, skill in snapshot.skills.items()
            },
        )

    def _summary(self, skill: StoredSkill) -> SkillSummary:
        return SkillSummary(
            name=skill.name,
            description=skill.description,
            owner=skill_owner(skill.text),
            team=team_of(skill.plugin),
            plugin=skill.plugin,
            updated_at=skill.updated_at,
            has_cover=_cover(skill.files) is not None,
            source_url=HttpUrl(
                f"https://github.com/{self._repository.name}/tree/main/{skill.folder}"
            ),
        )


def _marketplace(snapshot: Snapshot) -> _Marketplace:
    try:
        return _Marketplace.model_validate_json(snapshot.marketplace)
    except ValidationError as error:
        logger.error("skills marketplace file could not be read")
        raise SkillsUnavailableError from error


def _cover(files: Mapping[str, bytes]) -> str | None:
    return next(
        (name for name in _COVER_TYPES if 0 < len(files.get(name, b"")) <= _MAX_COVER_BYTES),
        None,
    )


def _data_url(name: str, content: bytes) -> str:
    return f"data:{_COVER_TYPES[name]};base64,{base64.b64encode(content).decode()}"


def _checked_files(proposal: SkillProposal) -> dict[str, bytes]:
    files = {file.path: file.content for file in proposal.files}
    if (
        SKILL_FILE not in files
        or len(files) != len(proposal.files)
        or sum(map(len, files.values())) > MAX_SKILL_BYTES
        or not all(map(_is_safe_path, files))
    ):
        raise SkillInvalidError
    return files


def _is_safe_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return "/".join(parts) == path and all(
        _SAFE_PART.fullmatch(part) and not _PRIVATE_FILE.fullmatch(part) for part in parts
    )


def _checked_name(text: str) -> str:
    if not header_field(text, "description"):
        raise SkillInvalidError
    try:
        return _Name.model_validate(header_field(text, "name")).root
    except ValidationError as error:
        raise SkillInvalidError from error


def _new_plugin(snapshot: Snapshot, plugin: str, team: str) -> dict[str, bytes]:
    description = f"Skills from the {team} team."
    marketplace = _marketplace(snapshot)
    listed: dict[str, JsonValue] = {
        "name": plugin,
        "description": description,
        "source": f"./plugins/{plugin}",
        "category": "development",
    }
    extended = marketplace.model_copy(update={"plugins": (*marketplace.plugins, listed)})
    return {
        MARKETPLACE_PATH: _json_file(extended.model_dump(mode="json")),
        f"plugins/{plugin}/.claude-plugin/plugin.json": _json_file(
            {"name": plugin, "description": description, "author": {"name": "Sarj"}}
        ),
    }


def _json_file(value: JsonValue) -> bytes:
    return f"{json.dumps(value, indent=2, ensure_ascii=False)}\n".encode()
