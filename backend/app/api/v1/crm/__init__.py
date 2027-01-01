from fastapi import APIRouter

from app.api.v1.crm import (
    analytics,
    assistant,
    call_sync,
    config,
    customers,
    dashboard,
    facebook,
    imports,
    leads,
    meetings,
    reports,
    sales_activity,
    sms,
    visits,
    workload,
)

crm_router = APIRouter(prefix="/crm", tags=["CRM"])
crm_router.include_router(dashboard.router)
crm_router.include_router(config.router)
crm_router.include_router(leads.router)
crm_router.include_router(visits.router)
crm_router.include_router(customers.router)
crm_router.include_router(imports.router)
crm_router.include_router(sms.router)
crm_router.include_router(call_sync.router)
crm_router.include_router(meetings.router)
crm_router.include_router(sales_activity.router)
crm_router.include_router(facebook.router)
crm_router.include_router(reports.router)
crm_router.include_router(analytics.router)
crm_router.include_router(workload.router)
crm_router.include_router(assistant.router)
