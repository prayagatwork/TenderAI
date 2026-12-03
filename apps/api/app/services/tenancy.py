from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Tenant


DEFAULT_TENANT_SLUG = "pilot-msme"


def ownership_scope(partner_account_id: int | None) -> str:
    if partner_account_id is None:
        return "tenant"
    if isinstance(partner_account_id, bool) or not isinstance(partner_account_id, int) or partner_account_id < 1:
        raise ValueError("partner_account_id must be a positive integer")
    return f"partner:{partner_account_id}"


def default_tenant(db: Session) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == DEFAULT_TENANT_SLUG))
    if tenant is None:
        raise HTTPException(status_code=500, detail="Default tenant has not been initialized")
    return tenant
