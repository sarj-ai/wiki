import sqlalchemy as sa

from alembic import op


revision = "0034_scoped_drive_grant"
down_revision = "0033_dormant_google_grant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("scoped_drive_grant", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("users", "scoped_drive_grant")
