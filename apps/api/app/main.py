from contextlib import asynccontextmanager
import re
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.config import get_settings
from app.db.compat import ensure_runtime_schema
from app.db.session import Base, SessionLocal, engine
from app.routers import admin, companies, partner, reports, tenders, v1
from app.services.seed import ensure_seed_data
from app.services.operational_readiness import operational_dependency_readiness
from app.services.source_ingestion import sync_source_registry

settings = get_settings()
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def request_id_from_header(value: str | None) -> str:
    if value and REQUEST_ID_PATTERN.fullmatch(value):
        return value
    return uuid4().hex


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.is_deployed:
        settings.assert_production_ready()
        # Production schema changes are applied by Alembic before the service
        # starts. Runtime DDL and demo seed writes are intentionally disabled.
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    else:
        Base.metadata.create_all(bind=engine)
        ensure_runtime_schema(engine)
        with SessionLocal() as db:
            ensure_seed_data(db)
            sync_source_registry(db)
            db.commit()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0-rc.1",
        description="Enterprise AI tender intelligence and bid readiness API.",
        docs_url="/docs" if settings.api_docs_enabled else None,
        redoc_url="/redoc" if settings.api_docs_enabled else None,
        openapi_url="/openapi.json" if settings.api_docs_enabled else None,
        lifespan=lifespan,
    )

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=settings.cors_allow_credentials,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-API-Key", "X-Request-ID"],
        expose_headers=[
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "RateLimit-Reset",
            "Retry-After",
            "X-Content-SHA256",
            "X-Request-ID",
            "X-TenderAI-Object-ID",
            "X-TenderAI-Replacements",
        ],
        max_age=600,
    )

    @app.middleware("http")
    async def security_headers(request, call_next):
        request_id = request_id_from_header(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers.setdefault("X-Request-ID", request_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name, "environment": settings.environment}

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name, "environment": settings.environment}

    @app.get("/ready", response_model=None)
    def ready() -> dict[str, object] | JSONResponse:
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "database": "unavailable"},
            )
        if not settings.is_deployed:
            return {"status": "ready", "database": "ok"}
        controls = settings.production_readiness()
        dependencies = operational_dependency_readiness(settings)
        payload = {
            "status": "ready" if controls["ready"] and dependencies.ready else "not_ready",
            "database": "ok",
            "controls": controls["checks"],
            "dependencies": dependencies.checks,
        }
        if payload["status"] != "ready":
            return JSONResponse(status_code=503, content=payload)
        return payload

    app.include_router(v1.router, prefix=settings.api_prefix)
    if settings.legacy_api_enabled:
        app.include_router(tenders.router, prefix=settings.api_prefix)
        app.include_router(companies.router, prefix=settings.api_prefix)
        app.include_router(reports.router, prefix=settings.api_prefix)
        app.include_router(partner.router, prefix=settings.api_prefix)
        app.include_router(admin.router, prefix=settings.api_prefix)
    return app


app = create_app()
