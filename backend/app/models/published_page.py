from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.identifiers import FileId, UploadId, UserId


class PublishedPage(Base):
    __tablename__ = "published_pages"

    file_id: Mapped[FileId] = mapped_column(Text, primary_key=True)
    owner_user_id: Mapped[UserId] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    upload_id: Mapped[UploadId] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


Index(
    "ix_published_pages_owner_created",
    PublishedPage.owner_user_id,
    PublishedPage.created_at,
    PublishedPage.file_id,
)
