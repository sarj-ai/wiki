from datetime import datetime
import uuid

from sqlalchemy import Boolean, CheckConstraint, DateTime, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.identifiers import DriveId, FileId, GoogleUserId, UserId


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(encrypted_access_token IS NULL) = (google_access_token_expires_at IS NULL)",
            name="ck_users_google_access_pair",
        ),
        CheckConstraint(
            "(google_refresh_lease_owner IS NULL) = (google_refresh_lease_until IS NULL)",
            name="ck_users_google_lease_pair",
        ),
        CheckConstraint(
            "google_refresh_lease_owner IS NULL OR encrypted_refresh_token IS NOT NULL",
            name="ck_users_google_lease_credential",
        ),
        CheckConstraint("google_token_generation >= 0", name="ck_users_google_generation"),
        CheckConstraint("token_version >= 0", name="ck_users_token_version"),
    )

    id: Mapped[UserId] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    show_non_doc_files: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    hidden_workspace_ids: Mapped[list[DriveId]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    folder_icons: Mapped[dict[FileId, str | None]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    sort_orders: Mapped[dict[DriveId, float]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    google_id: Mapped[GoogleUserId] = mapped_column(Text, unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(Text)
    encrypted_access_token: Mapped[str | None] = mapped_column(Text)
    scoped_drive_grant: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    dormant_google_grant: Mapped[str | None] = mapped_column(Text)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text)
    google_access_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    google_token_generation: Mapped[int] = mapped_column(
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    google_refresh_lease_owner: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    google_refresh_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_version: Mapped[int] = mapped_column(
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
