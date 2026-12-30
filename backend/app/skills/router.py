from typing import Annotated

from fastapi import APIRouter, Body, Depends, Response, status

from app.auth.dependencies import get_current_user
from app.models.user import User
from app.openapi import authentication_responses
from app.skills.dependencies import skills_service_dep
from app.skills.schemas import (
    ProposedSkill,
    SkillCatalog,
    SkillDetails,
    SkillName,
    SkillProposal,
)
from app.skills.service import SkillsService


_NEVER_CACHED = "private, no-store"


class SkillsRouter:
    @staticmethod
    def build() -> APIRouter:
        router = APIRouter(prefix="/skills", tags=["skills"], responses=authentication_responses())

        @router.get(
            "",
            response_model=SkillCatalog,
            status_code=status.HTTP_200_OK,
            operation_id="list_skills",
        )
        async def list_skills(
            skills: Annotated[SkillsService, Depends(skills_service_dep)],
            response: Response,
        ) -> SkillCatalog:
            response.headers["Cache-Control"] = _NEVER_CACHED
            return await skills.catalog()

        @router.get(
            "/{name}",
            response_model=SkillDetails,
            status_code=status.HTTP_200_OK,
            operation_id="read_skill",
        )
        async def read_skill(
            name: SkillName,
            skills: Annotated[SkillsService, Depends(skills_service_dep)],
            response: Response,
        ) -> SkillDetails:
            response.headers["Cache-Control"] = _NEVER_CACHED
            return await skills.read(name)

        @router.post(
            "",
            response_model=ProposedSkill,
            status_code=status.HTTP_201_CREATED,
            operation_id="propose_skill",
        )
        async def propose_skill(
            proposal: Annotated[SkillProposal, Body()],
            user: Annotated[User, Depends(get_current_user)],
            skills: Annotated[SkillsService, Depends(skills_service_dep)],
        ) -> ProposedSkill:
            return await skills.propose(proposal, requested_by=user.display_name or user.email)

        return router
