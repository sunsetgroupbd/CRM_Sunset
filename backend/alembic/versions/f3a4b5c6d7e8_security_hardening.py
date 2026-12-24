"""Security hardening: user token version, scrub secrets from old audit rows.

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-24
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "f3a4b5c6d7e8"
down_revision = "e2f3a4b5c6d7"
branch_labels = None
depends_on = None

SENSITIVE_KEYS = ("password_hash", "failed_login_attempts", "locked_until", "token_version")


def _scrub(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or not any(key in value for key in SENSITIVE_KEYS):
        return None
    return {key: item for key, item in value.items() if key not in SENSITIVE_KEYS}


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("token_version", sa.Integer(), server_default="0", nullable=False))

    # Earlier user updates copied the whole row, including the password hash, into the audit log.
    bind = op.get_bind()
    audit = sa.table(
        "audit_logs",
        sa.column("id", sa.String),
        sa.column("old_values", sa.JSON),
        sa.column("new_values", sa.JSON),
    )
    rows = bind.execute(
        sa.select(audit.c.id, audit.c.old_values, audit.c.new_values).where(
            sa.text("entity_type = 'user'")
        )
    ).all()
    for row_id, old_values, new_values in rows:
        changes = {}
        cleaned_old = _scrub(old_values)
        if cleaned_old is not None:
            changes["old_values"] = cleaned_old
        cleaned_new = _scrub(new_values)
        if cleaned_new is not None:
            changes["new_values"] = cleaned_new
        if changes:
            bind.execute(sa.update(audit).where(audit.c.id == row_id).values(**changes))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("token_version")
