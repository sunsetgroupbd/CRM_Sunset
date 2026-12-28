from fastapi import APIRouter

from app.api.v1 import approvals, auth, employees, misc, organization, people, roles, settings, users
from app.api.v1.crm import crm_router

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(organization.router)
api_router.include_router(employees.router)
api_router.include_router(users.router)
api_router.include_router(people.router)
api_router.include_router(roles.router)
api_router.include_router(approvals.router)
api_router.include_router(settings.router)
api_router.include_router(misc.router)
api_router.include_router(crm_router)
