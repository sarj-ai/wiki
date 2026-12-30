from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints


RepositoryName = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9._-]*$")
]


class SkillsSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    REPOSITORY: RepositoryName = "sarj-ai/agent-markaz"
    GITHUB_TOKEN: Annotated[SecretStr, Field(min_length=1)] | None = None
