"""Sales chain: G.L > C.O > T.L > Employee, stored on employees.

Every link is optional. A person may only name people above their own level:

* C.O       -> G.L
* T.L       -> G.L, C.O
* Employee  -> G.L, C.O, T.L
* G.L and Admin name nobody.

The chain replaces hand-made CRM teams. ``sync_groups`` keeps one ``CrmTeam`` per active
G.L / C.O / T.L who has an active CRM user. The group's members are the leader plus every
user below them (directly or through someone in between). The rest of the CRM (lead scope,
reassigning, team filters, reports) keeps reading ``crm_teams`` / ``crm_team_members``.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import CrmTeam, CrmTeamMember, Employee, User

LEVELS = ("admin", "gl", "co", "tl", "employee")
LEVEL_LABELS = {"admin": "Admin", "gl": "G.L", "co": "C.O", "tl": "T.L", "employee": "Employee"}
LEADER_LEVELS = ("gl", "co", "tl")
SLOTS = ("gl", "co", "tl")
SLOT_LABELS = {"gl": "G.L", "co": "C.O", "tl": "T.L"}
# Which links each level may fill.
ALLOWED_SLOTS = {"admin": (), "gl": (), "co": ("gl",), "tl": ("gl", "co"), "employee": ("gl", "co", "tl")}

# Supabase profiles.role -> level, used only when the CRM user is first created.
LEVEL_BY_SUPABASE_ROLE = {"ADMIN": "admin", "GL": "gl", "CO": "co", "TL": "tl", "EMPLOYEE": "employee", "CR": "employee"}


def slot_column(slot: str) -> str:
    return f"{slot}_employee_id"


def validate_chain(db: Session, employee_id: str | None, level: str, links: dict[str, str | None]) -> dict[str, str | None]:
    """Check level and links. Returns the three links, with empty ones as None."""
    if level not in LEVELS:
        raise AppError(422, "Choose Admin, G.L, C.O, T.L or Employee.", "invalid_level")
    allowed = ALLOWED_SLOTS[level]
    result: dict[str, str | None] = {}
    for slot in SLOTS:
        value = (links.get(slot) or "").strip() or None
        if value and slot not in allowed:
            raise AppError(
                422,
                f"A {LEVEL_LABELS[level]} cannot have a {SLOT_LABELS[slot]}.",
                "invalid_chain",
            )
        if value:
            if value == employee_id:
                raise AppError(422, "A person cannot report to themselves.", "invalid_chain")
            target = db.get(Employee, value)
            if target is None or target.status != "active":
                raise AppError(422, f"Choose an active {SLOT_LABELS[slot]}.", "invalid_chain")
            if target.level != slot:
                raise AppError(
                    422,
                    f"{target.full_name} is not a {SLOT_LABELS[slot]}.",
                    "invalid_chain",
                )
        result[slot] = value
    return result


def apply_chain(employee: Employee, level: str, links: dict[str, str | None]) -> None:
    employee.level = level
    for slot in SLOTS:
        setattr(employee, slot_column(slot), links.get(slot))


def clear_broken_links(db: Session, employee: Employee) -> int:
    """After ``employee`` changed level or left, drop links to them that no longer fit. Returns how many."""
    cleared = 0
    for slot in SLOTS:
        if employee.level == slot and employee.status == "active":
            continue
        column = getattr(Employee, slot_column(slot))
        for other in db.scalars(select(Employee).where(column == employee.id)).all():
            setattr(other, slot_column(slot), None)
            cleared += 1
    return cleared


def cascade_down(db: Session, employee: Employee) -> set[str]:
    """Everyone below ``employee`` follows it: they take its links above its own level
    (a T.L's C.O and G.L, a C.O's G.L). Returns the ids of the people that changed."""
    changed: set[str] = set()

    def walk(head: Employee, seen: set[str]) -> None:
        if head.level not in LEADER_LEVELS or head.id in seen:
            return
        seen.add(head.id)
        above = SLOTS[: SLOTS.index(head.level)]
        column = getattr(Employee, slot_column(head.level))
        for other in db.scalars(select(Employee).where(column == head.id, Employee.id != head.id)).all():
            for slot in above:
                value = getattr(head, slot_column(slot))
                if getattr(other, slot_column(slot)) != value:
                    setattr(other, slot_column(slot), value)
                    changed.add(other.id)
            walk(other, seen)

    walk(employee, set())
    db.flush()
    return changed


def level_for_supabase_role(role: str | None) -> str:
    return LEVEL_BY_SUPABASE_ROLE.get((role or "").strip().upper(), "employee")


# --------------------------------------------------------------------------- #
# Groups (the automatic CRM teams)
# --------------------------------------------------------------------------- #
def _below(children: dict[str, set[str]], root: str) -> set[str]:
    seen: set[str] = set()
    stack = list(children.get(root, ()))
    while stack:
        current = stack.pop()
        if current in seen or current == root:
            continue
        seen.add(current)
        stack.extend(children.get(current, ()))
    return seen


def sync_groups(db: Session) -> None:
    """Rebuild the automatic teams from the chain. Safe to call any time; it only changes what differs."""
    db.flush()
    employees = db.execute(
        select(
            Employee.id,
            Employee.full_name,
            Employee.employee_code,
            Employee.level,
            Employee.status,
            Employee.gl_employee_id,
            Employee.co_employee_id,
            Employee.tl_employee_id,
        )
    ).all()
    users = db.execute(select(User.id, User.employee_id, User.status).where(User.employee_id.is_not(None))).all()
    user_of = {row.employee_id: row for row in users}

    children: dict[str, set[str]] = {}
    for row in employees:
        for parent in (row.gl_employee_id, row.co_employee_id, row.tl_employee_id):
            if parent:
                children.setdefault(parent, set()).add(row.id)

    teams = db.scalars(select(CrmTeam).order_by(CrmTeam.is_active.desc(), CrmTeam.created_at)).all()
    by_leader: dict[str, CrmTeam] = {}
    for team in teams:
        if team.leader_user_id and team.leader_user_id not in by_leader:
            by_leader[team.leader_user_id] = team
    memberships: dict[str, set[str]] = {}
    for team_id, user_id in db.execute(select(CrmTeamMember.team_id, CrmTeamMember.user_id)).all():
        memberships.setdefault(team_id, set()).add(user_id)

    wanted: dict[str, tuple[str, str, set[str], int]] = {}  # leader user id -> (name, description, members, order)
    order = {"gl": 1, "co": 2, "tl": 3}
    for row in employees:
        if row.level not in LEADER_LEVELS or row.status != "active":
            continue
        account = user_of.get(row.id)
        if account is None or account.status != "active":
            continue
        members = {account.id}
        for employee_id in _below(children, row.id):
            below = user_of.get(employee_id)
            if below is not None:
                members.add(below.id)
        label = LEVEL_LABELS[row.level]
        wanted[account.id] = (f"{row.full_name} ({label})", f"{label} {row.employee_code}", members, order[row.level])

    used_names = {team.name.lower(): team.id for team in teams}
    kept: set[str] = set()
    for leader_id, (name, description, members, sort_order) in wanted.items():
        team = by_leader.get(leader_id)
        if team is None:
            team = CrmTeam(leader_user_id=leader_id, name=_free_name(name, description, used_names, None))
            db.add(team)
            db.flush()
            used_names[team.name.lower()] = team.id
        elif team.name != name:
            fresh = _free_name(name, description, used_names, team.id)
            if fresh != team.name:
                used_names.pop(team.name.lower(), None)
                team.name = fresh
                used_names[fresh.lower()] = team.id
        team.description = description
        team.is_active = True
        team.sort_order = sort_order
        kept.add(team.id)
        _set_members(db, team.id, memberships.get(team.id, set()), members)

    for team in teams:
        if team.id in kept:
            continue
        if team.is_active:
            team.is_active = False
        _set_members(db, team.id, memberships.get(team.id, set()), set())
    db.flush()


def _free_name(name: str, description: str, used: dict[str, str], team_id: str | None) -> str:
    for candidate in (name, f"{name} {description.split(' ')[-1]}"):
        owner = used.get(candidate.lower())
        if owner is None or owner == team_id:
            return candidate[:150]
    index = 2
    while True:
        candidate = f"{name} {index}"[:150]
        owner = used.get(candidate.lower())
        if owner is None or owner == team_id:
            return candidate
        index += 1


def _set_members(db: Session, team_id: str, current: set[str], wanted: set[str]) -> None:
    for user_id in current - wanted:
        row = db.scalar(select(CrmTeamMember).where(CrmTeamMember.team_id == team_id, CrmTeamMember.user_id == user_id))
        if row is not None:
            db.delete(row)
    for user_id in wanted - current:
        db.add(CrmTeamMember(team_id=team_id, user_id=user_id))


def group_for_user(db: Session, user_id: str | None) -> str | None:
    """The group a person's leads belong to: their own group if they lead one, else the nearest
    leader above them (T.L, then C.O, then G.L)."""
    if not user_id:
        return None
    user = db.get(User, user_id)
    if user is None:
        return None
    own = db.scalar(select(CrmTeam.id).where(CrmTeam.leader_user_id == user.id, CrmTeam.is_active.is_(True)).limit(1))
    if own:
        return own
    employee = db.get(Employee, user.employee_id) if user.employee_id else None
    if employee is not None:
        for parent_id in (employee.tl_employee_id, employee.co_employee_id, employee.gl_employee_id):
            if not parent_id:
                continue
            team_id = db.scalar(
                select(CrmTeam.id)
                .join(User, User.id == CrmTeam.leader_user_id)
                .where(User.employee_id == parent_id, CrmTeam.is_active.is_(True))
                .limit(1)
            )
            if team_id:
                return team_id
    return db.scalar(
        select(CrmTeamMember.team_id)
        .join(CrmTeam, CrmTeam.id == CrmTeamMember.team_id)
        .where(CrmTeamMember.user_id == user.id, CrmTeam.is_active.is_(True))
        .limit(1)
    )
