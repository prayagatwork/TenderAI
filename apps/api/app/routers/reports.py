from collections import defaultdict
from datetime import UTC, datetime
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Company, CompanyDocument, MatchReport, Tender
from app.schemas.dtos import (
    BidCopilotOut,
    BidCopilotRequest,
    BidReadinessOut,
    BidReadinessBatchOut,
    BidReadinessBatchRequest,
    BidReadinessRequest,
    DocumentGapAnalyticsOut,
    MatchReportOut,
    MatchRequest,
    PortalHandoffPackageOut,
    PromptContractOut,
    RfpResponseDraftOut,
    RfpResponseDraftRequest,
    TenderShortlistOut,
)
from app.services.audit import audit
from app.services.ai_assist import build_ai_assist
from app.services.bid_copilot import build_bid_copilot
from app.services.handoff import build_portal_handoff_package
from app.services.matching import analyze_match, build_match_report
from app.services.prompt_contract import prompt_contract
from app.services.rfp_drafting import draft_rfp_response
from app.services.tenancy import default_tenant

router = APIRouter(prefix="/reports", tags=["reports"])


MODEL_VERSION = "hybrid-v1-bid-readiness"


def monetization_signal(summary: dict[str, int | str]) -> str:
    if int(summary.get("critical_blockers", 0)) > 0:
        return "assisted_bid_pack"
    if int(summary.get("review_requirements", 0)) > 0:
        return "paid_readiness_report"
    if int(summary.get("ready_requirements", 0)) > 0:
        return "portal_handoff_upsell"
    return "detail_extraction_upsell"


def monetization_details(summary: dict[str, int | str], signal: str, ai_sales_copy: str = "") -> dict:
    critical = int(summary.get("critical_blockers", 0))
    review = int(summary.get("review_requirements", 0))
    missing = int(summary.get("missing_requirements", 0))
    saved_minutes = int(summary.get("estimated_prep_saved_minutes", 0))
    review_minutes = int(summary.get("estimated_review_remaining_minutes", 0))
    price_bands = {
        "assisted_bid_pack": "INR 7,500-25,000 per tender",
        "paid_readiness_report": "INR 1,999-5,999 per report",
        "portal_handoff_upsell": "INR 2,500-10,000 per handoff",
        "detail_extraction_upsell": "INR 499-1,999 per tender",
    }
    labels = {
        "assisted_bid_pack": "Assisted Bid Pack",
        "paid_readiness_report": "Paid Readiness Report",
        "portal_handoff_upsell": "Portal Handoff Pack",
        "detail_extraction_upsell": "AI Detail Review",
    }
    if critical:
        reason = f"{critical} critical blocker(s) can be converted into an assisted bid-pack workflow."
        opportunity = "high"
    elif review or missing:
        reason = f"{review + missing} item(s) need buyer-side review before bid submission."
        opportunity = "medium"
    else:
        reason = "The bidder appears close to ready; sell handoff, final checks, or monitoring."
        opportunity = "low"
    return {
        "upsell_type": labels.get(signal, signal.replace("_", " ").title()),
        "suggested_price_band": price_bands.get(signal, "INR 499-25,000 depending on review depth"),
        "sales_copy": ai_sales_copy or "Add this AI readiness package beside the tender detail page to convert interested bidders into paid bid-support leads.",
        "reason": reason,
        "estimated_hours_saved": round(saved_minutes / 60, 1),
        "estimated_manual_review_minutes": review_minutes,
        "bid_support_revenue_opportunity": opportunity,
    }


def analysis_payload(analysis) -> dict:
    return {
        "score_breakdown": analysis.score_breakdown,
        "score_rationale": analysis.score_rationale,
        "evidence_matrix": [
            {
                "requirement": item.required,
                "status": item.status,
                "matched_document": item.matched_document,
                "document_status": item.document_status,
                "confidence": item.confidence,
                "reason": item.reason,
            }
            for item in analysis.evidence_matrix
        ],
        "requirement_matrix": [
            {
                "requirement_id": item.requirement_id,
                "requirement_type": item.requirement_type,
                "requirement": item.requirement,
                "source_text": item.source_text,
                "source_field": item.source_field,
                "severity": item.severity,
                "status": item.status,
                "threshold_inr": item.threshold_inr,
                "period": item.period,
                "evidence_needed": list(item.evidence_needed),
                "matched_document": item.matched_document,
                "document_status": item.document_status,
                "confidence": item.confidence,
                "action_required": item.action_required,
                "owner": item.owner,
                "disqualification_risk": item.disqualification_risk,
            }
            for item in analysis.requirement_matrix
        ],
        "bid_plan": [
            {
                "step_id": item.step_id,
                "priority": item.priority,
                "owner": item.owner,
                "status": item.status,
                "action": item.action,
                "reason": item.reason,
            }
            for item in analysis.bid_plan
        ],
        "bid_pack_manifest": [
            {
                "requirement_id": item.requirement_id,
                "document_name": item.document_name,
                "source": item.source,
                "readiness": item.readiness,
                "action_required": item.action_required,
            }
            for item in analysis.bid_pack_manifest
        ],
        "automation_summary": analysis.automation_summary,
        "red_flags": analysis.red_flags,
    }


def ai_payload(ai_assist) -> dict:
    return {
        "analysis_mode": ai_assist.analysis_mode,
        "ai_confidence": ai_assist.ai_confidence,
        "review_required": ai_assist.review_required,
        "llm_used": ai_assist.llm_used,
        "executive_summary": ai_assist.executive_summary,
        "buyer_explanation": ai_assist.buyer_explanation,
        "sales_copy": ai_assist.sales_copy,
    }


def readiness_fingerprint(analysis) -> str:
    payload = {
        "model_version": MODEL_VERSION,
        "score": analysis.score,
        "provenance": analysis.provenance,
        "requirements": [
            {
                "id": item.requirement_id,
                "status": item.status,
                "risk": item.disqualification_risk,
                "document": item.matched_document,
            }
            for item in analysis.requirement_matrix
        ],
        "summary": analysis.automation_summary,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return digest[:20]


def serialize_match_report(report: MatchReport) -> dict:
    analysis = analyze_match(report.tender, report.company)
    ai_assist = build_ai_assist(report.tender, report.company, analysis)
    signal = monetization_signal(analysis.automation_summary)
    return {
        "id": report.id,
        "tender_id": report.tender_id,
        "company_id": report.company_id,
        "score": report.score,
        "eligibility_status": report.eligibility_status,
        "deadline_risk": report.deadline_risk,
        "missing_documents": report.missing_documents,
        "weak_documents": report.weak_documents,
        "strengths": report.strengths,
        "recommendations": report.recommendations,
        "source_provenance": report.source_provenance,
        "model_version": report.model_version,
        "created_at": report.created_at,
        **analysis_payload(analysis),
        "monetization_signal": signal,
        "monetization_signal_details": monetization_details(analysis.automation_summary, signal, ai_assist.sales_copy),
        "ai_assist": ai_payload(ai_assist),
        "readiness_fingerprint": readiness_fingerprint(analysis),
    }


def transient_tender_from_input(tender_payload, partner_reference: str = "") -> Tender:
    return Tender(
        id=0,
        source_portal=tender_payload.source_portal or "External tender feed",
        source_url=tender_payload.source_url or tender_payload.detail_url or "external://tender-source",
        detail_url=tender_payload.detail_url or tender_payload.source_url or "external://tender-detail",
        tender_id=tender_payload.tender_id or partner_reference or "external-tender",
        reference_number=tender_payload.reference_number or partner_reference or "external-reference",
        title=tender_payload.title,
        buyer_organisation=tender_payload.buyer_organisation,
        buyer_department=tender_payload.buyer_department,
        tender_type=tender_payload.tender_type,
        tender_category=tender_payload.tender_category,
        product_category=tender_payload.product_category,
        work_description=tender_payload.work_description,
        location=tender_payload.location,
        tender_value_inr=tender_payload.tender_value_inr,
        emd_amount_inr=tender_payload.emd_amount_inr,
        tender_fee_inr=tender_payload.tender_fee_inr,
        published_date=tender_payload.published_date,
        submission_deadline=tender_payload.submission_deadline,
        bid_opening_date=tender_payload.bid_opening_date,
        period_of_work_days=tender_payload.period_of_work_days,
        required_documents=tender_payload.required_documents,
        document_names=tender_payload.document_names,
        document_links=tender_payload.document_links,
    )


def transient_tender_from_payload(payload: BidReadinessRequest) -> Tender:
    return transient_tender_from_input(payload.tender, payload.partner_reference)


def transient_company_from_payload(payload: BidReadinessRequest) -> Company:
    company_payload = payload.company
    company = Company(
        id=0,
        tenant_id=0,
        name=company_payload.name,
        legal_name=company_payload.legal_name,
        industry=company_payload.industry,
        location=company_payload.location,
        gstin=company_payload.gstin,
        pan=company_payload.pan,
        annual_turnover_inr=company_payload.annual_turnover_inr,
        years_experience=company_payload.years_experience,
        capabilities=company_payload.capabilities,
        certifications=company_payload.certifications,
    )
    company.documents = [
        CompanyDocument(
            id=index,
            company_id=0,
            document_type=document.document_type,
            file_name=document.file_name,
            status=document.status,
            confidence=document.confidence,
        )
        for index, document in enumerate(company_payload.documents, start=1)
    ]
    return company


@router.get("", response_model=list[MatchReportOut])
def list_reports(db: Session = Depends(get_db)) -> list[dict]:
    tenant = default_tenant(db)
    stmt = (
        select(MatchReport)
        .join(Company)
        .where(Company.tenant_id == tenant.id)
        .order_by(MatchReport.created_at.desc())
        .limit(50)
    )
    return [serialize_match_report(report) for report in db.scalars(stmt).all()]


@router.get("/prompt-contract", response_model=PromptContractOut)
def get_prompt_contract() -> dict[str, str]:
    return prompt_contract()


@router.get("/integration-contract")
def integration_contract() -> dict:
    return {
        "product": "AI Bid Readiness Engine for Existing Tender Platforms",
        "model_version": MODEL_VERSION,
        "buyer_positioning": (
            "Classic Tender already owns tender discovery, tender details, and source documents. "
            "This module adds AI readiness scoring, bidder document-gap analytics, and bid-support upsell workflows."
        ),
        "integration_modes": [
            {
                "mode": "stateless_api",
                "endpoint": "POST /api/reports/bid-readiness",
                "best_for": "Existing tender platforms that already store tender details, source documents, bidder profiles, and document metadata.",
            },
            {
                "mode": "classic_tender_partner_api",
                "endpoint": "POST /api/partner/readiness-check",
                "best_for": "Embedding a readiness widget beside Classic Tender's existing tender detail and document pages.",
            },
            {
                "mode": "managed_workspace",
                "endpoint": "POST /api/reports/check-match",
                "best_for": "White-label deployments that use TenderAI's company vault and tender ingestion workspace.",
            },
            {
                "mode": "portfolio_intelligence",
                "endpoint": "GET /api/reports/shortlist/{company_id}",
                "best_for": "Daily bidder-specific tender recommendations, no-go filtering, and sales prioritization.",
            },
            {
                "mode": "document_gap_upsell",
                "endpoint": "GET /api/reports/document-gaps/{company_id}",
                "best_for": "Consultants and tender platforms selling document-readiness or assisted-bid packages.",
            },
        ],
        "output_modules": [
            "ai_assist",
            "automation_summary",
            "requirement_matrix",
            "bid_plan",
            "bid_pack_manifest",
            "red_flags",
            "monetization_signal",
            "monetization_signal_details",
            "markdown_brief_export",
        ],
        "website_upgrade_slots": [
            "Tender detail page: add 'AI bid readiness' widget beside existing tender documents.",
            "Bidder dashboard: add ranked opportunity shortlist.",
            "Document vault: add recurring missing-document pack recommendations.",
            "Consultant workspace: add owner-level bid action plan and exportable brief.",
            "Pricing page: add premium readiness report and assisted bid-pack upsells.",
        ],
        "guardrails": [
            "No automated final submission.",
            "No CAPTCHA/DSC/OTP bypass.",
            "Use confidence and red flags for human review routing.",
            "Keep official portal handoff for legal submission controls.",
        ],
    }


def readiness_response(payload: BidReadinessRequest) -> dict:
    tender = transient_tender_from_payload(payload)
    company = transient_company_from_payload(payload)
    analysis = analyze_match(tender, company)
    ai_assist = build_ai_assist(tender, company, analysis, allow_llm=True)
    signal = monetization_signal(analysis.automation_summary)
    return {
        "partner_reference": payload.partner_reference,
        "score": analysis.score,
        "eligibility_status": analysis.eligibility_status,
        "deadline_risk": analysis.deadline_risk,
        "missing_documents": analysis.missing_documents,
        "weak_documents": analysis.weak_documents,
        "strengths": analysis.strengths,
        "recommendations": analysis.recommendations,
        "source_provenance": analysis.provenance,
        "model_version": MODEL_VERSION,
        **analysis_payload(analysis),
        "monetization_signal": signal,
        "monetization_signal_details": monetization_details(analysis.automation_summary, signal, ai_assist.sales_copy),
        "ai_assist": ai_payload(ai_assist),
        "readiness_fingerprint": readiness_fingerprint(analysis),
        "integration_notes": [
            "Stateless white-label readiness response; no TenderAI database persistence is required.",
            "Use partner_reference to map this response back to the buyer platform's tender or CRM record.",
            "Final bid submission must remain a human-controlled official portal handoff.",
        ],
    }


@router.post("/bid-readiness", response_model=BidReadinessOut)
def bid_readiness(payload: BidReadinessRequest) -> dict:
    return readiness_response(payload)


@router.post("/bid-readiness/batch", response_model=BidReadinessBatchOut)
def bid_readiness_batch(payload: BidReadinessBatchRequest) -> dict:
    company = transient_company_from_payload(payload)
    items = []
    for index, tender_payload in enumerate(payload.tenders, start=1):
        tender = transient_tender_from_input(tender_payload, payload.partner_reference)
        analysis = analyze_match(tender, company)
        ai_assist = build_ai_assist(tender, company, analysis)
        summary = analysis.automation_summary
        signal = monetization_signal(summary)
        items.append(
            {
                "partner_tender_id": tender_payload.tender_id or tender_payload.reference_number or f"batch-{index}",
                "reference_number": tender.reference_number,
                "title": tender.title,
                "score": analysis.score,
                "eligibility_status": analysis.eligibility_status,
                "deadline_risk": analysis.deadline_risk,
                "automation_confidence": int(summary["automation_confidence"]),
                "critical_blockers": int(summary["critical_blockers"]),
                "missing_requirements": int(summary["missing_requirements"]),
                "recommended_next_step": str(summary["recommended_next_step"]),
                "monetization_signal": signal,
                "monetization_signal_details": monetization_details(summary, signal, ai_assist.sales_copy),
                "analysis_mode": ai_assist.analysis_mode,
                "red_flags": analysis.red_flags,
                "readiness_fingerprint": readiness_fingerprint(analysis),
            }
        )

    ranked = sorted(
        items,
        key=lambda item: (
            int(item["critical_blockers"]),
            {"closed": 3, "critical": 2, "watch": 1}.get(item["deadline_risk"], 0),
            -int(item["score"]),
            -int(item["automation_confidence"]),
        ),
    )
    return {
        "partner_reference": payload.partner_reference,
        "total": len(ranked),
        "items": ranked,
    }


@router.post("/check-match", response_model=MatchReportOut, status_code=201)
def check_match(payload: MatchRequest, db: Session = Depends(get_db)) -> dict:
    tenant = default_tenant(db)
    tender = db.get(Tender, payload.tender_id)
    company = db.get(Company, payload.company_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")
    report = build_match_report(tender, company)
    db.add(report)
    db.flush()
    audit(
        db,
        "match_report.created",
        "match_report",
        report.id,
        {"tender_id": tender.id, "company_id": company.id, "score": report.score},
    )
    db.commit()
    db.refresh(report)
    return serialize_match_report(report)


@router.post("/copilot", response_model=BidCopilotOut)
def bid_copilot(payload: BidCopilotRequest, db: Session = Depends(get_db)) -> dict:
    tenant = default_tenant(db)
    tender = db.get(Tender, payload.tender_id)
    company = db.get(Company, payload.company_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")

    result = build_bid_copilot(tender, company, payload.question, allow_llm=True)
    audit(
        db,
        "bid_copilot.answered",
        "tender",
        tender.id,
        {
            "company_id": company.id,
            "analysis_mode": result.analysis_mode,
            "llm_used": result.llm_used,
            "confidence": result.confidence,
        },
    )
    db.commit()
    return {
        "tender_id": tender.id,
        "company_id": company.id,
        "question": payload.question,
        "answer": result.answer,
        "confidence": result.confidence,
        "analysis_mode": result.analysis_mode,
        "llm_used": result.llm_used,
        "review_required": result.review_required,
        "evidence": [
            {
                "source_type": item.source_type,
                "label": item.label,
                "detail": item.detail,
                "status": item.status,
            }
            for item in result.evidence
        ],
        "recommended_actions": result.recommended_actions,
        "suggested_questions": result.suggested_questions,
    }


@router.post("/rfp-response-draft", response_model=RfpResponseDraftOut)
def rfp_response_draft(payload: RfpResponseDraftRequest, db: Session = Depends(get_db)) -> dict:
    tenant = default_tenant(db)
    tender = db.get(Tender, payload.tender_id)
    company = db.get(Company, payload.company_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")

    result = draft_rfp_response(tender, company, payload.question, payload.tone)
    audit(
        db,
        "rfp_response.drafted",
        "tender",
        tender.id,
        {"company_id": company.id, "tone": payload.tone, "confidence": result.confidence},
    )
    db.commit()
    return {
        "tender_id": tender.id,
        "company_id": company.id,
        "question": payload.question,
        "tone": payload.tone,
        "draft": result.draft,
        "evidence_used": result.evidence_used,
        "assumptions": result.assumptions,
        "follow_up_actions": result.follow_up_actions,
        "confidence": result.confidence,
    }


@router.post("/portal-handoff", response_model=PortalHandoffPackageOut)
def portal_handoff(payload: MatchRequest, db: Session = Depends(get_db)) -> PortalHandoffPackageOut:
    tenant = default_tenant(db)
    tender = db.get(Tender, payload.tender_id)
    company = db.get(Company, payload.company_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")

    package = build_portal_handoff_package(tender, company)
    audit(
        db,
        "portal_handoff.generated",
        "tender",
        tender.id,
        {"tender_id": tender.id, "company_id": company.id, "prompt_version": package.prompt_version},
    )
    db.commit()
    return package


@router.get("/shortlist/{company_id}", response_model=TenderShortlistOut)
def tender_shortlist(
    company_id: int,
    limit: int = Query(25, ge=1, le=100),
    min_data_quality: int = Query(0, ge=0, le=100),
    db: Session = Depends(get_db),
) -> dict:
    tenant = default_tenant(db)
    company = db.get(Company, company_id)
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")

    tenders = list(
        db.scalars(
            select(Tender)
            .order_by(Tender.id.desc())
            .limit(max(limit * 4, limit))
        ).all()
    )
    tenders = [tender for tender in tenders if tender.data_quality_score >= min_data_quality]

    items = []
    for tender in tenders:
        analysis = analyze_match(tender, company)
        summary = analysis.automation_summary
        items.append(
            {
                "tender_id": tender.id,
                "reference_number": tender.reference_number,
                "title": tender.title,
                "buyer_organisation": tender.buyer_organisation,
                "submission_deadline": tender.submission_deadline,
                "score": analysis.score,
                "eligibility_status": analysis.eligibility_status,
                "deadline_risk": analysis.deadline_risk,
                "data_quality_score": tender.data_quality_score,
                "automation_confidence": int(summary["automation_confidence"]),
                "critical_blockers": int(summary["critical_blockers"]),
                "ready_requirements": int(summary["ready_requirements"]),
                "missing_requirements": int(summary["missing_requirements"]),
                "recommended_next_step": str(summary["recommended_next_step"]),
                "monetization_signal": monetization_signal(summary),
                "red_flags": analysis.red_flags,
            }
        )

    def shortlist_rank(item: dict) -> tuple[int, int, int, int, int]:
        deadline_penalty = {"closed": 3, "critical": 2, "watch": 1}.get(item["deadline_risk"], 0)
        return (
            int(item["critical_blockers"]),
            deadline_penalty,
            -int(item["score"]),
            -int(item["automation_confidence"]),
            -int(item["data_quality_score"]),
        )

    ranked = sorted(items, key=shortlist_rank)[:limit]
    go_count = sum(1 for item in ranked if item["score"] >= 82 and item["critical_blockers"] == 0)
    review_count = sum(1 for item in ranked if item["score"] >= 60 and item["critical_blockers"] <= 3) - go_count
    no_go_count = len(ranked) - go_count - review_count
    return {
        "company_id": company.id,
        "company_name": company.name,
        "generated_at": datetime.now(UTC),
        "total_considered": len(tenders),
        "go_count": go_count,
        "review_count": review_count,
        "no_go_count": no_go_count,
        "items": ranked,
    }


@router.get("/document-gaps/{company_id}", response_model=DocumentGapAnalyticsOut)
def document_gap_analytics(
    company_id: int,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    tenant = default_tenant(db)
    company = db.get(Company, company_id)
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")

    tenders = list(db.scalars(select(Tender).order_by(Tender.id.desc()).limit(limit)).all())
    gaps: dict[str, dict] = defaultdict(
        lambda: {
            "missing_count": 0,
            "weak_count": 0,
            "critical_blocker_count": 0,
            "affected_tender_ids": set(),
            "affected_references": set(),
        }
    )
    for tender in tenders:
        analysis = analyze_match(tender, company)
        for item in analysis.requirement_matrix:
            if item.status not in {"missing", "weak"}:
                continue
            evidence = item.requirement
            bucket = gaps[evidence]
            if item.status == "missing":
                bucket["missing_count"] += 1
            else:
                bucket["weak_count"] += 1
            if item.disqualification_risk == "critical_blocker":
                bucket["critical_blocker_count"] += 1
            bucket["affected_tender_ids"].add(tender.id)
            bucket["affected_references"].add(tender.reference_number)

    def gap_priority(item: tuple[str, dict]) -> tuple[int, int, int]:
        _, values = item
        return (
            -int(values["critical_blocker_count"]),
            -int(values["missing_count"]),
            -len(values["affected_tender_ids"]),
        )

    top_gaps = []
    for evidence, values in sorted(gaps.items(), key=gap_priority)[:15]:
        missing_count = int(values["missing_count"])
        weak_count = int(values["weak_count"])
        critical_count = int(values["critical_blocker_count"])
        if critical_count:
            recommended_action = f"Create or renew {evidence} first; it is repeatedly blocking bid readiness."
            signal = "assisted_document_pack"
        elif missing_count:
            recommended_action = f"Upload reusable {evidence} evidence into the company vault."
            signal = "document_vault_upsell"
        else:
            recommended_action = f"Human reviewer should verify {evidence} against tender-specific thresholds."
            signal = "paid_human_review"
        top_gaps.append(
            {
                "evidence": evidence,
                "missing_count": missing_count,
                "weak_count": weak_count,
                "critical_blocker_count": critical_count,
                "affected_tender_ids": sorted(values["affected_tender_ids"]),
                "affected_references": sorted(values["affected_references"])[:12],
                "recommended_action": recommended_action,
                "monetization_signal": signal,
            }
        )

    documents = list(company.documents)
    verified_documents = sum(1 for document in documents if document.status == "verified")
    expired_or_review = sum(1 for document in documents if document.status in {"expired", "needs_review"})
    if not top_gaps:
        recommended_bundle = "No recurring document gap detected in the analyzed tender set; sell monitoring and portal handoff."
    elif top_gaps[0]["critical_blocker_count"]:
        recommended_bundle = "Critical Bid Pack: resolve the top recurring blockers before expanding tender alerts."
    else:
        recommended_bundle = "Readiness Review Pack: validate weak evidence and improve reusable vault coverage."

    return {
        "company_id": company.id,
        "company_name": company.name,
        "generated_at": datetime.now(UTC),
        "tenders_analyzed": len(tenders),
        "vault_documents": len(documents),
        "verified_documents": verified_documents,
        "expired_or_review_documents": expired_or_review,
        "top_gaps": top_gaps,
        "recommended_bundle": recommended_bundle,
    }


def markdown_list(values: list[str], fallback: str = "None") -> str:
    items = [value for value in values if value]
    if not items:
        return f"- {fallback}"
    return "\n".join(value if value.startswith("- ") else f"- {value}" for value in items)


def match_report_markdown(report: MatchReport) -> str:
    payload = serialize_match_report(report)
    summary = payload["automation_summary"] or {}
    red_flags = payload["red_flags"]
    bid_plan = payload["bid_plan"][:8]
    manifest = payload["bid_pack_manifest"][:12]
    requirement_matrix = payload["requirement_matrix"][:12]

    def split_value(value: str) -> list[str]:
        return [part.strip() for part in (value or "").split("|") if part.strip()]

    plan_lines = [
        f"- **{item['priority']} / {item['owner']}**: {item['action']} ({item['reason']})"
        for item in bid_plan
    ]
    manifest_lines = [
        f"- `{item['requirement_id']}` {item['document_name']} - {item['readiness'].replace('_', ' ')}"
        for item in manifest
    ]
    requirement_lines = [
        f"- `{item['requirement_id']}` {item['requirement']} - {item['status']} / {item['disqualification_risk']}"
        for item in requirement_matrix
    ]

    return "\n".join(
        [
            f"# TenderAI Bid Readiness Brief",
            "",
            f"**Tender:** {report.tender.title}",
            f"**Reference:** {report.tender.reference_number}",
            f"**Company:** {report.company.name}",
            f"**Score:** {payload['score']}/100",
            f"**Eligibility:** {payload['eligibility_status']}",
            f"**Deadline risk:** {payload['deadline_risk']}",
            f"**Model:** {payload['model_version']}",
            "",
            "## Automation Summary",
            "",
            f"- Automation confidence: {summary.get('automation_confidence', 0)}%",
            f"- Ready requirements: {summary.get('ready_requirements', 0)}/{summary.get('total_requirements', 0)}",
            f"- Critical blockers: {summary.get('critical_blockers', 0)}",
            f"- Estimated prep saved: {summary.get('estimated_prep_saved_minutes', 0)} minutes",
            f"- Estimated review remaining: {summary.get('estimated_review_remaining_minutes', 0)} minutes",
            f"- Next step: {summary.get('recommended_next_step', '')}",
            "",
            "## Red Flags",
            "",
            markdown_list(red_flags),
            "",
            "## Missing Documents",
            "",
            markdown_list(split_value(payload["missing_documents"])),
            "",
            "## Weak Evidence",
            "",
            markdown_list(split_value(payload["weak_documents"])),
            "",
            "## Compliance Work Order",
            "",
            markdown_list(requirement_lines),
            "",
            "## Bid Action Plan",
            "",
            markdown_list(plan_lines),
            "",
            "## Bid Pack Manifest",
            "",
            markdown_list(manifest_lines),
            "",
            "## Provenance",
            "",
            markdown_list(split_value(payload["source_provenance"])),
            "",
            "> This brief supports bid preparation and human portal handoff. It is not an automated bid submission instruction.",
        ]
    )


@router.get("/{report_id}/brief.md")
def export_report_brief(report_id: int, db: Session = Depends(get_db)) -> Response:
    tenant = default_tenant(db)
    report = db.get(MatchReport, report_id)
    if report is None or report.company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Report not found")
    return Response(
        content=match_report_markdown(report),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="tenderai-report-{report.id}.md"'},
    )


@router.get("/{report_id}", response_model=MatchReportOut)
def get_report(report_id: int, db: Session = Depends(get_db)) -> dict:
    tenant = default_tenant(db)
    report = db.get(MatchReport, report_id)
    if report is None or report.company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Report not found")
    return serialize_match_report(report)
