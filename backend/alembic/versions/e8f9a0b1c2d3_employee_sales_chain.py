"""Sales chain on employees: level (admin / G.L / C.O / T.L / employee) and optional G.L, C.O, T.L links.

Existing CRM teams are carried over: a team's leader becomes a T.L and its members get that T.L.
Admin and Super Admin users become level admin, Team Leader role users become T.L.

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "e8f9a0b1c2d3"
down_revision = "d7e8f9a0b1c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("employees") as batch:
        batch.add_column(sa.Column("level", sa.String(length=20), server_default="employee", nullable=False))
        batch.add_column(sa.Column("gl_employee_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("co_employee_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("tl_employee_id", sa.String(length=36), nullable=True))
        for slot in ("gl", "co", "tl"):
            batch.create_foreign_key(
                op.f(f"fk_employees_{slot}_employee_id_employees"),
                "employees",
                [f"{slot}_employee_id"],
                ["id"],
                ondelete="SET NULL",
            )
            batch.create_index(op.f(f"ix_employees_{slot}_employee_id"), [f"{slot}_employee_id"], unique=False)

    bind = op.get_bind()
    employees = sa.table(
        "employees",
        sa.column("id", sa.String),
        sa.column("level", sa.String),
        sa.column("tl_employee_id", sa.String),
    )
    users = sa.table("users", sa.column("id", sa.String), sa.column("employee_id", sa.String), sa.column("role_id", sa.String))
    roles = sa.table("roles", sa.column("id", sa.String), sa.column("slug", sa.String))
    teams = sa.table(
        "crm_teams", sa.column("id", sa.String), sa.column("leader_user_id", sa.String), sa.column("is_active", sa.Boolean)
    )
    members = sa.table("crm_team_members", sa.column("team_id", sa.String), sa.column("user_id", sa.String))

    employee_of = {
        user_id: employee_id
        for user_id, employee_id in bind.execute(sa.select(users.c.id, users.c.employee_id)).all()
        if employee_id
    }
    levels: dict[str, str] = {}
    for employee_id, slug in bind.execute(
        sa.select(users.c.employee_id, roles.c.slug)
        .select_from(users.join(roles, roles.c.id == users.c.role_id))
        .where(users.c.employee_id.is_not(None))
    ).all():
        if slug in ("super_admin", "admin"):
            levels[employee_id] = "admin"
        elif slug == "team_leader":
            levels.setdefault(employee_id, "tl")

    tl_of: dict[str, str] = {}
    for team_id, leader_id in bind.execute(
        sa.select(teams.c.id, teams.c.leader_user_id).where(teams.c.is_active.is_(True), teams.c.leader_user_id.is_not(None))
    ).all():
        leader_employee = employee_of.get(leader_id)
        if not leader_employee:
            continue
        levels.setdefault(leader_employee, "tl")
        for (member_id,) in bind.execute(sa.select(members.c.user_id).where(members.c.team_id == team_id)).all():
            member_employee = employee_of.get(member_id)
            if member_employee and member_employee != leader_employee:
                tl_of.setdefault(member_employee, leader_employee)

    for employee_id, level in levels.items():
        bind.execute(employees.update().where(employees.c.id == employee_id).values(level=level))
    for employee_id, leader_employee in tl_of.items():
        if levels.get(employee_id, "employee") == "employee":
            bind.execute(employees.update().where(employees.c.id == employee_id).values(tl_employee_id=leader_employee))


def downgrade() -> None:
    with op.batch_alter_table("employees") as batch:
        for slot in ("tl", "co", "gl"):
            batch.drop_index(op.f(f"ix_employees_{slot}_employee_id"))
            batch.drop_constraint(op.f(f"fk_employees_{slot}_employee_id_employees"), type_="foreignkey")
        batch.drop_column("tl_employee_id")
        batch.drop_column("co_employee_id")
        batch.drop_column("gl_employee_id")
        batch.drop_column("level")
