from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_partner_api_key
from app.core.config import get_settings
from app.db.session import get_db
from app.models import PartnerUsageLog
from app.routers.reports import MODEL_VERSION, readiness_response
from app.schemas.dtos import PartnerIntegrationStatusOut, PartnerReadinessOut, PartnerReadinessRequest
from app.services.prompt_contract import PROMPT_VERSION

router = APIRouter(prefix="/partner", tags=["partner"])


@router.post("/readiness-check", response_model=PartnerReadinessOut)
def readiness_check(
    payload: PartnerReadinessRequest,
    request: Request,
    actor: str = Depends(require_partner_api_key),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    settings = get_settings()
    clean_idempotency_key = (idempotency_key or "").strip()[:160]
    if clean_idempotency_key:
        existing = db.scalar(
            select(PartnerUsageLog)
            .where(PartnerUsageLog.buyer_account_id == payload.buyer_account_id)
            .where(PartnerUsageLog.idempotency_key == clean_idempotency_key)
            .order_by(PartnerUsageLog.created_at.desc())
        )
        if existing is not None:
            return json.loads(existing.response_json)

    response = readiness_response(payload)
    ai = response["ai_assist"]
    summary = response["automation_summary"]
    monetization = response["monetization_signal_details"]
    request_id = getattr(request.state, "request_id", "")
    widget_payload = {
        "component": "classic_tender_ai_readiness_widget",
        "surface": payload.integration_surface,
        "score": response["score"],
        "status": response["eligibility_status"],
        "headline": ai["executive_summary"],
        "primary_cta": "Get assisted bid pack" if summary["critical_blockers"] else "Export readiness brief",
        "secondary_cta": "View document gaps",
        "blockers": response["red_flags"][:4],
        "top_actions": response["bid_plan"][:4],
        "monetization": response["monetization_signal_details"],
    }
    partner_response = {
        **response,
        "integration_surface": payload.integration_surface,
        "buyer_account_id": payload.buyer_account_id,
        "request_id": request_id,
        "integration_notes": [
            "Partner usage metadata, readiness fingerprint, and the replayable response are logged for audit and idempotency.",
            "Raw tender source documents and bidder file contents are not persisted by this partner endpoint.",
            "Final bid submission must remain a human-controlled official portal handoff.",
        ],
        "widget_payload": widget_payload,
        "integration_security": {
            "authenticated_actor": actor,
            "auth_mode": "api_key" if settings.api_key_auth_required else "development_disabled",
            "request_id": request_id,
            "idempotency_key": clean_idempotency_key,
            "llm_used": ai["llm_used"],
            "model_version": response["model_version"],
        },
        "acquisition_pitch": [
            "Embed this beside Classic Tender's existing tender documents; no tender ingestion migration is required.",
            "Use the score and blocker copy to convert tender visitors into paid readiness reports and assisted bid packs.",
            "Keep portal submission human-controlled while using AI for document gap analysis and bid-work allocation.",
        ],
    }
    db.add(
        PartnerUsageLog(
            request_id=request_id,
            idempotency_key=clean_idempotency_key,
            actor=actor,
            buyer_account_id=payload.buyer_account_id,
            partner_reference=payload.partner_reference,
            integration_surface=payload.integration_surface,
            tender_reference=payload.tender.reference_number or payload.tender.tender_id,
            company_name=payload.company.name,
            score=response["score"],
            eligibility_status=response["eligibility_status"],
            critical_blockers=summary["critical_blockers"],
            missing_requirements=summary["missing_requirements"],
            monetization_signal=response["monetization_signal"],
            bid_support_revenue_opportunity=monetization["bid_support_revenue_opportunity"],
            estimated_hours_saved=monetization["estimated_hours_saved"],
            analysis_mode=ai["analysis_mode"],
            llm_used=ai["llm_used"],
            readiness_fingerprint=response["readiness_fingerprint"],
            response_json=json.dumps(partner_response, sort_keys=True),
        )
    )
    db.commit()
    return partner_response


@router.get("/integration-status", response_model=PartnerIntegrationStatusOut)
def integration_status() -> PartnerIntegrationStatusOut:
    settings = get_settings()
    auth_configured = bool(settings.partner_api_key_list)
    ready = (not settings.api_key_auth_required) or auth_configured
    return PartnerIntegrationStatusOut(
        status="ready" if ready else "configuration_required",
        model_version=MODEL_VERSION,
        prompt_version=PROMPT_VERSION,
        default_model=settings.openai_model,
        api_key_auth_required=settings.api_key_auth_required,
        partner_auth_configured=auth_configured,
        llm_enabled=bool(settings.openai_api_key.strip()),
        supported_surfaces=["tender_detail", "bidder_dashboard", "document_vault", "consultant_workspace"],
        guardrails=[
            "No CAPTCHA, DSC, OTP, login-wall, or session-bypass automation.",
            "No official portal auto-submit; final submission remains human-controlled.",
            "Deterministic rules fallback remains available when OpenAI is not configured.",
            "Readiness responses include a stable fingerprint and request ID for buyer audit trails.",
        ],
        response_features=[
            "AI readiness widget payload",
            "Requirement matrix",
            "Bid action plan",
            "Bid pack manifest",
            "Monetization signal",
            "Readiness fingerprint",
        ],
    )
