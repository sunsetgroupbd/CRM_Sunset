"""Sales activity: who made the move (admin), for exchanges and junk leads.

Revision ID: d7e8f9a0b1c2
Revises: c6d7e8f9a0b1
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = "d7e8f9a0b1c2"
down_revision = "c6d7e8f9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("crm_sales_activities") as batch:
        batch.add_column(sa.Column("by_user_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("by_job_id", sa.String(length=30), nullable=True))
        batch.add_column(sa.Column("by_name", sa.String(length=150), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("crm_sales_activities") as batch:
        batch.drop_column("by_name")
        batch.drop_column("by_job_id")
        batch.drop_column("by_user_id")
