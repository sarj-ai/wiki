from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
import yaml


_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


class WorkflowEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | None = None
    uses: str = ""
    condition: str | bool | None = Field(default=None, alias="if")
    env: Mapping[str, str] = {}
    inputs: Mapping[str, str | bool | int] = Field(default={}, alias="with")
    continue_on_error: str | bool | None = Field(default=None, alias="continue-on-error")


class WorkflowStep(WorkflowEntry):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | None = None
    run: str = ""
    shell: str = ""
    working_directory: str | None = Field(default=None, alias="working-directory")


class WorkflowJob(WorkflowEntry):
    model_config = ConfigDict(frozen=True, extra="ignore")

    runs_on: str | None = Field(default=None, alias="runs-on")
    needs: str | Sequence[str] = ()
    outputs: Mapping[str, str] = {}
    permissions: Mapping[str, str] | None = None
    steps: Sequence[WorkflowStep] = ()


class WorkflowInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    default: str | bool | int | None = None


class WorkflowTrigger(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")

    branches: Sequence[str] = ()
    paths: Sequence[str] = ()
    paths_ignore: Sequence[str] = Field(default=(), alias="paths-ignore")
    inputs: Mapping[str, WorkflowInput] = {}


class Workflow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    triggers: Mapping[str, WorkflowTrigger | None] | None = Field(default=None, alias="on")
    permissions: Mapping[str, str] | None = None
    jobs: Mapping[str, WorkflowJob]


def load_workflow(name: str) -> Workflow:
    return Workflow.model_validate(yaml.safe_load((_WORKFLOWS / f"{name}.yml").read_text()))
