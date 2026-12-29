from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.document_transform.gcs_uploads import load_upload, sign_upload
from app.drive.dependencies import drive_service_dep
from app.drive.service import DriveService
from app.models.user import User
from app.pages.directory import DrivePageDirectory, PageDirectory
from app.pages.drive import GooglePageStore
from app.pages.registry import PostgresPageRegistry
from app.pages.service import DrivePagesService, PagesService
from app.pages.uploads import GcsPageUploads


async def page_directory_dep(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    drive: Annotated[DriveService, Depends(drive_service_dep)],
) -> PageDirectory:
    return DrivePageDirectory(
        viewer=user.id,
        registry=PostgresPageRegistry(db),
        store=GooglePageStore(user=user, drive=drive),
    )


async def pages_service_dep(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    drive: Annotated[DriveService, Depends(drive_service_dep)],
) -> PagesService:
    return DrivePagesService(
        owner=user.id,
        registry=PostgresPageRegistry(db),
        store=GooglePageStore(user=user, drive=drive),
        uploads=GcsPageUploads(sign=sign_upload, load=load_upload),
    )
