#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import secrets

from sqlalchemy import select

from app.core.config import get_settings
from app.core.enterprise_auth import KNOWN_SCOPES, ROLE_SCOPES
from app.core.identity import derive_api_key_digest
from app.db.session import SessionLocal
from app.models import PartnerAccount, Tenant
from app.services.widget_sessions import canonical_origin


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Provision a tenant-bound TenderAI partner credential.")
    value.add_argument("--tenant-slug", required=True)
    value.add_argument("--name", required=True)
    value.add_argument("--slug", required=True)
    value.add_argument("--role", action="append", default=[])
    value.add_argument("--scope", action="append", default=[])
    value.add_argument("--origin", action="append", default=[])
    value.add_argument("--plan", choices=["pilot", "growth", "enterprise"], default="pilot")
    value.add_argument("--requests-per-minute", type=int, default=60)
    value.add_argument("--monthly-analysis-limit", type=int, default=1000)
    return value


def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    if len(settings.identity_hmac_pepper) < 32:
        raise SystemExit("IDENTITY_HMAC_PEPPER_B64 must decode to at least 32 bytes.")
    roles = sorted(set(role.strip().lower() for role in args.role if role.strip()))
    if any(role not in ROLE_SCOPES for role in roles):
        raise SystemExit("Unknown role. Use admin, analyst, reviewer, or viewer.")
    scopes = sorted(set(scope.strip().lower() for scope in args.scope if scope.strip()))
    if any(scope not in KNOWN_SCOPES for scope in scopes):
        raise SystemExit("Unknown scope requested.")
    if not scopes:
        scopes = sorted(set().union(*(ROLE_SCOPES[role] for role in roles))) if roles else []
    origins = sorted(
        set(canonical_origin(origin, allow_localhost=not settings.is_deployed) for origin in args.origin)
    )
    if not 1 <= args.requests_per_minute <= 100_000 or not 1 <= args.monthly_analysis_limit <= 10_000_000:
        raise SystemExit("Partner quotas are outside supported bounds.")
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant_slug))
        if tenant is None:
            raise SystemExit("Tenant slug was not found.")
        duplicate = db.scalar(
            select(PartnerAccount).where(
                PartnerAccount.tenant_id == tenant.id,
                PartnerAccount.slug == args.slug,
            )
        )
        if duplicate is not None:
            raise SystemExit("Partner slug already exists for this tenant.")
        for _attempt in range(10):
            api_key = "tai_live_" + secrets.token_urlsafe(32)
            prefix_exists = db.scalar(
                select(PartnerAccount.id).where(PartnerAccount.key_prefix == api_key[:16])
            )
            if prefix_exists is None:
                break
        else:
            raise SystemExit("Could not allocate a unique API-key prefix; retry provisioning.")
        account = PartnerAccount(
            tenant_id=tenant.id,
            name=args.name.strip(),
            slug=args.slug.strip(),
            key_prefix=api_key[:16],
            key_digest=derive_api_key_digest(api_key, settings.identity_hmac_pepper).hex(),
            roles_json=json.dumps(roles, separators=(",", ":")),
            scopes_json=json.dumps(scopes, separators=(",", ":")),
            allowed_origins_json=json.dumps(origins, separators=(",", ":")),
            plan_code=args.plan,
            requests_per_minute=args.requests_per_minute,
            monthly_analysis_limit=args.monthly_analysis_limit,
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        print(
            json.dumps(
                {
                    "partner_id": account.public_id,
                    "tenant_id": tenant.id,
                    "key_id": account.public_id,
                    "api_key": api_key,
                    "warning": "Store this API key now; TenderAI retains only its HMAC digest.",
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
