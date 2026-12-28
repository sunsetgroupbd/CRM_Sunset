import os
import shutil
import tempfile
from pathlib import Path

# Each pytest process gets its own SQLite file and upload folder, so two runs can never collide.
# Set TEST_DATABASE_URL / TEST_UPLOAD_DIR to choose them yourself.
_RUN_DIR = Path(tempfile.mkdtemp(prefix="sunset_pytest_"))

# Environment must be configured before importing the application.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(_RUN_DIR / 'test.db').as_posix()}"
os.environ["JWT_SECRET"] = "test-only-secret-do-not-use-in-production"
os.environ["INTEGRATION_ENCRYPTION_KEY"] = ""
os.environ["ADMIN_EMAIL"] = "admin@example.com"
os.environ["ADMIN_PASSWORD"] = "AdminDemo2026"
os.environ["ADMIN_NAME"] = "System Administrator"
os.environ["ENVIRONMENT"] = "test"
os.environ["UPLOAD_DIR"] = os.environ.get("TEST_UPLOAD_DIR") or str(_RUN_DIR / "uploads")
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
os.environ["LOGIN_MAX_ATTEMPTS"] = "5"
# Never reach the real Supabase from tests, even if backend/.env sets it.
os.environ["SUPABASE_DB_URL"] = ""
# Never pull from the real Call Dashboard in tests (no background fetch either).
os.environ["CALL_DASHBOARD_API_KEY"] = ""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import Base, SessionLocal, engine
from app.core.permissions import get_permissions
from app.core.security import hash_password
from app.main import app
from app.models import Role, RolePermission, User
from app.seed import seed



@pytest.fixture(autouse=True)
def reset_database():
    from app.core import rate_limit

    rate_limit.reset_all()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    seed()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def job_id_for(email: str) -> str:
    """Job ID of the user with this email, giving the user one first if it has none."""
    from app.services.employees import create_employee_for_user

    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == email.strip().lower()))
        assert user is not None, f"No user with email {email}"
        if user.employee is None:
            employee = create_employee_for_user(session, user)
            employee.phone = "01700000000"
            session.commit()
            session.refresh(user)
        return user.employee.employee_code


def login(client: TestClient, email: str = "admin@example.com", password: str = "AdminDemo2026"):
    response = client.post("/api/v1/auth/login", json={"job_id": job_id_for(email), "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def auth_headers(login_data: dict) -> dict:
    return {"Authorization": f"Bearer {login_data['access_token']}"}


@pytest.fixture(scope="session", autouse=True)
def cleanup_files():
    yield
    engine.dispose()
    shutil.rmtree(os.environ["UPLOAD_DIR"], ignore_errors=True)
    shutil.rmtree(_RUN_DIR, ignore_errors=True)


def make_group(db, leader: User, members: list[User] = (), level: str = "tl") -> str:
    """Make ``leader`` a G.L / C.O / T.L with ``members`` below them; returns the group (team) id.

    Groups replaced hand-made teams: they are built from the sales chain on employees.
    """
    from app.models import CrmTeam, Employee
    from app.services.employees import create_employee_for_user
    from app.services.sales_chain import sync_groups

    def employee_of(user: User) -> Employee:
        user = db.get(User, user.id)
        if user.employee_id is None:
            employee = create_employee_for_user(db, user)
            employee.phone = "01700000000"
            db.flush()
            return employee
        return db.get(Employee, user.employee_id)

    head = employee_of(leader)
    head.level = level
    for member in members:
        setattr(employee_of(member), f"{level}_employee_id", head.id)
    sync_groups(db)
    db.commit()
    return db.scalar(select(CrmTeam.id).where(CrmTeam.leader_user_id == leader.id, CrmTeam.is_active.is_(True)))


def create_user_with_permissions(
    db,
    email: str,
    name: str,
    permission_flags: dict[str, tuple[bool, bool, bool, bool]],
    role_slug: str | None = None,
) -> User:
    """Create a role + user for permission tests. Flags: (view_all, view, edit, delete)."""
    slug = role_slug or email.split("@")[0].replace(".", "_")
    role = Role(name=f"Role {slug}", slug=slug, description="Test role", is_system=False)
    db.add(role)
    db.flush()
    from app.models import PermissionGroup

    for group_code, (view_all, view, edit, delete) in permission_flags.items():
        group = db.scalar(select(PermissionGroup).where(PermissionGroup.code == group_code))
        db.add(
            RolePermission(
                role_id=role.id,
                permission_group_id=group.id,
                view_all=view_all,
                view=view,
                edit=edit,
                delete=delete,
            )
        )
    user = User(
        name=name,
        email=email,
        password_hash=hash_password("TestPass123"),
        role_id=role.id,
        status="active",
    )
    db.add(user)
    db.flush()
    from app.services.employees import create_employee_for_user

    employee = create_employee_for_user(db, user)
    employee.phone = "01700000000"
    db.commit()
    db.refresh(user)
    return user
