from typing import Protocol, override

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.identifiers import FileId, UploadId, UserId
from app.models.published_page import PublishedPage


class PageRegistry(Protocol):
    async def find_by_upload(self, owner: UserId, upload_id: UploadId) -> FileId | None: ...

    async def reserve(self, owner: UserId, upload_id: UploadId, file_id: FileId) -> FileId: ...

    async def is_owner(self, owner: UserId, file_id: FileId) -> bool: ...

    async def list_owned(
        self, owner: UserId, *, after: FileId | None, limit: int
    ) -> list[FileId]: ...


class PostgresPageRegistry(PageRegistry):
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    @override
    async def find_by_upload(self, owner: UserId, upload_id: UploadId) -> FileId | None:
        found = await self._db.scalar(
            select(PublishedPage.file_id).where(
                PublishedPage.owner_user_id == owner, PublishedPage.upload_id == upload_id
            )
        )
        await self._release_connection()
        return found

    @override
    async def reserve(self, owner: UserId, upload_id: UploadId, file_id: FileId) -> FileId:
        await self._db.execute(
            insert(PublishedPage)
            .values(file_id=file_id, owner_user_id=owner, upload_id=upload_id)
            .on_conflict_do_nothing(index_elements=[PublishedPage.upload_id])
        )
        await self._db.commit()
        if (reserved := await self.find_by_upload(owner, upload_id)) is None:
            msg = "A reserved page must be readable after commit"
            raise RuntimeError(msg)
        return reserved

    @override
    async def is_owner(self, owner: UserId, file_id: FileId) -> bool:
        found = await self._db.scalar(
            select(PublishedPage.file_id).where(
                PublishedPage.file_id == file_id, PublishedPage.owner_user_id == owner
            )
        )
        await self._release_connection()
        return found is not None

    @override
    async def list_owned(self, owner: UserId, *, after: FileId | None, limit: int) -> list[FileId]:
        position = tuple_(PublishedPage.created_at, PublishedPage.file_id)
        statement = select(PublishedPage.file_id).where(PublishedPage.owner_user_id == owner)
        if after is not None:
            cursor = (
                select(PublishedPage.created_at, PublishedPage.file_id)
                .where(PublishedPage.owner_user_id == owner, PublishedPage.file_id == after)
                .scalar_subquery()
            )
            statement = statement.where(position < cursor)
        rows = await self._db.scalars(
            statement.order_by(PublishedPage.created_at.desc(), PublishedPage.file_id.desc()).limit(
                limit
            )
        )
        file_ids = list(rows)
        await self._release_connection()
        return file_ids

    async def _release_connection(self) -> None:
        await self._db.commit()
