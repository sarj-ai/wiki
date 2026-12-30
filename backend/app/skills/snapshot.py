from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import io
from pathlib import PurePosixPath
import re
import tarfile

from app.skills.skill_file import header_field


MARKETPLACE_PATH = ".claude-plugin/marketplace.json"
SKILL_FILE = "SKILL.md"
PLUGIN_PREFIX = "sarj-"
_MAX_UNPACKED_BYTES = 50_000_000
_SKILL_PATH = re.compile(r"plugins/(?P<plugin>[^/]+)/skills/(?P<name>[^/]+)/(?P<file>.+)", re.ASCII)


@dataclass(frozen=True, slots=True)
class StoredSkill:
    name: str
    plugin: str
    folder: str
    description: str
    text: str
    files: Mapping[str, bytes]
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    commit: str
    marketplace: bytes
    plugins: frozenset[str]
    skills: Mapping[str, StoredSkill]


def read_archive(commit: str, archive: bytes) -> Snapshot | None:
    if (files := _unpack(archive)) is None:
        return None
    folders: dict[tuple[str, str], dict[str, bytes]] = {}
    plugins: set[str] = set()
    for path, content in files.items():
        match PurePosixPath(path).parts:
            case ("plugins", plugin, _, *_):
                plugins.add(plugin)
            case _:
                pass
        if (found := _SKILL_PATH.fullmatch(path)) is not None:
            folders.setdefault((found["plugin"], found["name"]), {})[found["file"]] = content
    skills: dict[str, StoredSkill] = {}
    for (plugin, name), contents in sorted(folders.items()):
        text = as_text(contents.get(SKILL_FILE, b""))
        if not text:
            continue
        skills.setdefault(
            name,
            StoredSkill(
                name=name,
                plugin=plugin,
                folder=f"plugins/{plugin}/skills/{name}",
                description=header_field(text, "description"),
                text=text,
                files=contents,
            ),
        )
    return Snapshot(
        commit=commit,
        marketplace=files.get(MARKETPLACE_PATH, b""),
        plugins=frozenset(plugins),
        skills=skills,
    )


def as_text(content: bytes) -> str | None:
    if b"\0" in content:
        return None
    try:
        return content.decode()
    except UnicodeDecodeError:
        return None


def team_of(plugin: str) -> str:
    words = plugin.removeprefix(PLUGIN_PREFIX).replace("-", " ")
    return words[:1].upper() + words[1:]


def plugin_of(team: str) -> str:
    return PLUGIN_PREFIX + "-".join(team.lower().split())


def _unpack(archive: bytes) -> dict[str, bytes] | None:
    files: dict[str, bytes] = {}
    size = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            size += member.size
            if size > _MAX_UNPACKED_BYTES:
                return None
            opened = tar.extractfile(member)
            _archive_folder, _, path = member.name.partition("/")
            if opened is not None and path:
                files[path] = opened.read()
    return files
