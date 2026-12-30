from typing import Annotated

from fastapi import Depends
import httpx

from app.auth.dependencies import get_current_user, http_client_dep
from app.config import settings
from app.models.user import User
from app.skills.errors import SkillsNotConnectedError
from app.skills.github import GitHubRepository
from app.skills.service import RepositorySkillsService, SkillsService


async def skills_service_dep(
    _user: Annotated[User, Depends(get_current_user)],
    http: Annotated[httpx.AsyncClient, Depends(http_client_dep)],
) -> SkillsService:
    if settings.SKILLS.GITHUB_TOKEN is None:
        raise SkillsNotConnectedError
    return RepositorySkillsService(
        GitHubRepository(
            http=http,
            token=settings.SKILLS.GITHUB_TOKEN,
            repository=settings.SKILLS.REPOSITORY,
        )
    )
