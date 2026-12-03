#!/usr/bin/env python3
from __future__ import annotations

import argparse

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import Tenant, User


def main() -> None:
    parser = argparse.ArgumentParser(description="Bind a local TenderAI user to an immutable OIDC subject.")
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--subject", required=True)
    args = parser.parse_args()
    settings = get_settings()
    if not settings.oidc_enabled:
        raise SystemExit("Configure the OIDC issuer, audience, and JWKS URL before binding users.")
    subject = args.subject.strip()
    if not subject or len(subject) > 255:
        raise SystemExit("OIDC subject must contain 1-255 characters.")

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant_slug.strip()))
        if tenant is None:
            raise SystemExit("Tenant slug was not found.")
        user = db.scalar(
            select(User).where(
                User.tenant_id == tenant.id,
                User.email == args.email.strip(),
                User.is_active.is_(True),
            )
        )
        if user is None:
            raise SystemExit("Active local user was not found.")
        collision = db.scalar(
            select(User).where(
                User.tenant_id == tenant.id,
                User.oidc_issuer == settings.oidc_issuer,
                User.oidc_subject == subject,
                User.id != user.id,
            )
        )
        if collision is not None:
            raise SystemExit("OIDC subject is already bound to another user.")
        user.oidc_issuer = settings.oidc_issuer
        user.oidc_subject = subject
        db.commit()
        print(f"Bound {user.email} to {settings.oidc_issuer} subject {subject}.")


if __name__ == "__main__":
    main()
