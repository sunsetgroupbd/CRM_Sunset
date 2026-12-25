import asyncio
import base64
import contextlib
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError, StatementError

from app.api.v1 import api_router
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import AppError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    from app.services import meeting_fetch

    # Pull meetings from the Call Dashboard every few minutes once its API key is set.
    task = asyncio.create_task(meeting_fetch.run_schedule()) if meeting_fetch.configured() else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


API_DOCS_BASE = f"{settings.api_v1_prefix}/docs"
API_DOCS_PATHS = {
    API_DOCS_BASE,
    f"{settings.api_v1_prefix}/redoc",
    f"{settings.api_v1_prefix}/openapi.json",
} if settings.serve_api_docs else set()


def is_api_docs_path(path: str) -> bool:
    return bool(API_DOCS_PATHS) and (path in API_DOCS_PATHS or path.startswith(f"{API_DOCS_BASE}/"))


def basic_auth_matches(header: str | None, username: str, password: str) -> bool:
    scheme, _, value = (header or "").partition(" ")
    if scheme.lower() != "basic" or not value.strip():
        return False
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    given_user, separator, given_password = decoded.partition(":")
    if not separator:
        return False
    return secrets.compare_digest(given_user, username) and secrets.compare_digest(given_password, password)


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    description="Sunset CRM API.",
    docs_url=API_DOCS_BASE if settings.serve_api_docs else None,
    redoc_url=f"{settings.api_v1_prefix}/redoc" if settings.serve_api_docs else None,
    openapi_url=f"{settings.api_v1_prefix}/openapi.json" if settings.serve_api_docs else None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def api_docs_basic_auth(request: Request, call_next):
    if settings.api_docs_credentials_set and is_api_docs_path(request.url.path):
        if not basic_auth_matches(
            request.headers.get("authorization"),
            settings.api_docs_username or "",
            settings.api_docs_password or "",
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "API docs sign-in required.", "code": "not_authenticated"},
                headers={"WWW-Authenticate": 'Basic realm="Sunset CRM API docs"'},
            )
    return await call_next(request)


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError):
    body = {"detail": exc.detail, "code": exc.code}
    if exc.extra is not None:
        body["errors"] = exc.extra
    return JSONResponse(status_code=exc.status_code, content=body)


FIELD_LABELS = {
    "email": "Email address",
    "password": "Password",
    "name": "Name",
    "code": "Code",
    "phone": "Mobile number",
    "new_password": "New password",
}


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    errors = []
    for error in exc.errors():
        location = [str(part) for part in error.get("loc", []) if part not in {"body", "query", "path"}]
        field = ".".join(location) or "form"
        label = FIELD_LABELS.get(location[-1] if location else "", field.replace("_", " ").title())
        message = error.get("msg", "Please check this value.")
        if error.get("type") == "missing":
            message = f"{label} is required."
        elif "email" in error.get("type", ""):
            message = "Please enter a valid email address."
        elif "too_short" in error.get("type", "") or "string_too_short" in error.get("type", ""):
            message = f"{label} is too short."
        else:
            message = message.replace("Value error, ", "")
        errors.append({"field": field, "message": message})
    first = errors[0]["message"] if errors else "Please check the form and try again."
    return JSONResponse(
        status_code=422,
        content={"detail": first, "code": "validation_error", "errors": errors},
    )


@app.exception_handler(IntegrityError)
async def integrity_error_handler(_request: Request, _exc: IntegrityError):
    return JSONResponse(
        status_code=409,
        content={"detail": "This record already exists or is still in use.", "code": "conflict"},
    )


def _bad_value_response() -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": "A value is out of range. Please check the dates and numbers.", "code": "value_out_of_range"},
    )


@app.exception_handler(OverflowError)
async def overflow_error_handler(_request: Request, _exc: OverflowError):
    # Dates like year 1 / 9999 or huge page numbers.
    return _bad_value_response()


@app.exception_handler(DataError)
async def data_error_handler(_request: Request, _exc: DataError):
    # PostgreSQL refuses a value that does not fit the column.
    return _bad_value_response()


@app.exception_handler(StatementError)
async def statement_error_handler(request: Request, exc: StatementError):
    if isinstance(exc.orig, (OverflowError, ValueError)):
        return _bad_value_response()
    raise exc


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path.startswith(settings.api_v1_prefix) and not is_api_docs_path(request.url.path):
        # API answers are data, never pages to render or cache in shared caches.
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.get("/health", tags=["System"])
def health():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        database = "ok"
        status = "ok"
    except Exception:
        database = "error"
        status = "degraded"
    return {"status": status, "database": database, "version": settings.version, "service": settings.app_name}


app.include_router(api_router, prefix=settings.api_v1_prefix)
