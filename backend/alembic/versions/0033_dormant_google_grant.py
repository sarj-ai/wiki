import sqlalchemy as sa

from alembic import op


revision = "0033_dormant_google_grant"
down_revision = "0032_published_pages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("dormant_google_grant", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "dormant_google_grant")
