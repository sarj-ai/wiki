import sqlalchemy as sa

from alembic import op


revision = "0032_published_pages"
down_revision = "0031_model_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mcp_grants",
        sa.Column("publish_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "published_pages",
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column(
            "owner_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("upload_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("upload_id", name="uq_published_pages_upload_id"),
    )
    op.create_index(
        "ix_published_pages_owner_created",
        "published_pages",
        ["owner_user_id", "created_at", "file_id"],
    )


def downgrade() -> None:
    op.drop_table("published_pages")
    op.drop_column("mcp_grants", "publish_allowed")
