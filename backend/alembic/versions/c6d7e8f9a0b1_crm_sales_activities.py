"""Sales activity (lead exchanges and dials) pulled from the Sunset Call Dashboard.

Revision ID: c6d7e8f9a0b1
Revises: b5c6d7e8f9a0
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = "c6d7e8f9a0b1"
down_revision = "b5c6d7e8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_sales_activities",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("lead_code", sa.String(length=40), nullable=True),
        sa.Column("customer_name", sa.String(length=150), nullable=True),
        sa.Column("customer_mobile", sa.String(length=20), nullable=True),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=30), nullable=True),
        sa.Column("employee_name", sa.String(length=150), nullable=True),
        sa.Column("from_user_id", sa.String(length=36), nullable=True),
        sa.Column("from_job_id", sa.String(length=30), nullable=True),
        sa.Column("from_name", sa.String(length=150), nullable=True),
        sa.Column("happened_at", sa.DateTime(), nullable=True),
        sa.Column("duration_sec", sa.Integer(), nullable=True),
        sa.Column("result", sa.String(length=60), nullable=True),
        sa.Column("connected", sa.Boolean(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("raw", sa.JSON(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "external_id", name="uq_crm_sales_activities_kind_external"),
    )
    op.create_index("ix_crm_sales_activities_kind_time", "crm_sales_activities", ["kind", "happened_at"])
    op.create_index("ix_crm_sales_activities_user_id", "crm_sales_activities", ["user_id"])
    op.create_index("ix_crm_sales_activities_from_user_id", "crm_sales_activities", ["from_user_id"])
    op.create_index("ix_crm_sales_activities_lead_id", "crm_sales_activities", ["lead_id"])


def downgrade() -> None:
    op.drop_index("ix_crm_sales_activities_lead_id", table_name="crm_sales_activities")
    op.drop_index("ix_crm_sales_activities_from_user_id", table_name="crm_sales_activities")
    op.drop_index("ix_crm_sales_activities_user_id", table_name="crm_sales_activities")
    op.drop_index("ix_crm_sales_activities_kind_time", table_name="crm_sales_activities")
    op.drop_table("crm_sales_activities")
