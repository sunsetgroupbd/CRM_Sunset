"""Meetings synced from the Sunset Call Dashboard.

Revision ID: a4b5c6d7e8f9
Revises: f3a4b5c6d7e8
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "a4b5c6d7e8f9"
down_revision = "f3a4b5c6d7e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_meetings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=30), nullable=False),
        sa.Column("employee_name", sa.String(length=150), nullable=True),
        sa.Column("meeting_date", sa.Date(), nullable=False),
        sa.Column("meeting_type", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("start_time", sa.String(length=5), nullable=True),
        sa.Column("end_time", sa.String(length=5), nullable=True),
        sa.Column("duration_min", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("cancel_reason", sa.String(length=255), nullable=True),
        sa.Column("purpose", sa.String(length=30), nullable=True),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("customer_name", sa.String(length=150), nullable=True),
        sa.Column("customer_mobile", sa.String(length=20), nullable=True),
        sa.Column("customer_lead_code", sa.String(length=30), nullable=True),
        sa.Column("customer_stage", sa.String(length=10), nullable=True),
        sa.Column("clients", sa.Integer(), nullable=False),
        sa.Column("guests", sa.Integer(), nullable=False),
        sa.Column("extra_clients", sa.Integer(), nullable=False),
        sa.Column("extra_guests", sa.Integer(), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(), nullable=False),
        sa.Column("synced_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["campaign_id"], ["crm_campaigns.id"], name=op.f("fk_crm_meetings_campaign_id_crm_campaigns"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["lead_id"], ["crm_leads.id"], name=op.f("fk_crm_meetings_lead_id_crm_leads"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_crm_meetings_user_id_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crm_meetings")),
        sa.UniqueConstraint("external_id", name=op.f("uq_crm_meetings_external_id")),
    )
    with op.batch_alter_table("crm_meetings", schema=None) as batch_op:
        batch_op.create_index("ix_crm_meetings_meeting_date", ["meeting_date"], unique=False)
        batch_op.create_index("ix_crm_meetings_user_date", ["user_id", "meeting_date"], unique=False)
        batch_op.create_index("ix_crm_meetings_lead_id", ["lead_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("crm_meetings", schema=None) as batch_op:
        batch_op.drop_index("ix_crm_meetings_lead_id")
        batch_op.drop_index("ix_crm_meetings_user_date")
        batch_op.drop_index("ix_crm_meetings_meeting_date")
    op.drop_table("crm_meetings")
