"""Link a Call Dashboard meeting to the lead activity it wrote.

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "b5c6d7e8f9a0"
down_revision = "a4b5c6d7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("crm_meetings") as batch:
        batch.add_column(sa.Column("lead_activity_id", sa.String(length=36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("crm_meetings") as batch:
        batch.drop_column("lead_activity_id")
