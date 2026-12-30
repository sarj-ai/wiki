from datetime import datetime
from typing import Annotated

from pydantic import Base64Bytes, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints


MAX_SKILL_FILES = 50
MAX_SKILL_BYTES = 600_000

SkillName = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", min_length=1, max_length=64)
]
TeamName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, pattern=r"^[A-Za-z][A-Za-z0-9 ]*$", min_length=1, max_length=40
    ),
]
SkillOwner = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, pattern=r"^[^\r\n\x00-\x1f]+$", min_length=1, max_length=60
    ),
]


class _SkillModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class SkillSummary(_SkillModel):
    name: str
    description: str
    owner: str | None
    team: str
    plugin: str
    updated_at: datetime | None
    has_cover: bool
    source_url: HttpUrl


class SkillCatalog(_SkillModel):
    repository: str
    marketplace: str
    skills: tuple[SkillSummary, ...]


class SkillFile(_SkillModel):
    path: str
    text: str | None


class SkillDetails(_SkillModel):
    name: str
    cover: str | None
    files: tuple[SkillFile, ...]


class ProposedFile(_SkillModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    content: Base64Bytes


class SkillProposal(_SkillModel):
    owner: SkillOwner
    team: TeamName
    files: Annotated[tuple[ProposedFile, ...], Field(min_length=1, max_length=MAX_SKILL_FILES)]


class ProposedSkill(_SkillModel):
    name: str
    pull_request_url: HttpUrl
