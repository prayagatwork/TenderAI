from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings
from app.models import Company, Tender
from app.services.matching import MatchAnalysis


@dataclass(frozen=True)
class AIAssistResult:
    analysis_mode: str
    ai_confidence: int
    review_required: bool
    llm_used: bool
    executive_summary: str
    buyer_explanation: str
    sales_copy: str


def _rule_summary(tender: Tender, company: Company, analysis: MatchAnalysis) -> AIAssistResult:
    summary = analysis.automation_summary
    blockers = int(summary.get("critical_blockers", 0))
    missing = int(summary.get("missing_requirements", 0))
    review = int(summary.get("review_requirements", 0))
    next_step = str(summary.get("recommended_next_step", "Run bid readiness review."))
    if blockers:
        posture = "No-Go until critical evidence is resolved"
    elif review or missing:
        posture = "Review before commercial pricing"
    else:
        posture = "Go for commercial review"
    explanation = (
        f"{company.name} scores {analysis.score}/100 for {tender.reference_number or tender.title}. "
        f"{blockers} critical blocker(s), {missing} missing requirement(s), and {review} review item(s) were detected. "
        f"Next action: {next_step}"
    )
    return AIAssistResult(
        analysis_mode="rules_only",
        ai_confidence=int(summary.get("automation_confidence", 0)),
        review_required=bool(blockers or missing or review or analysis.red_flags),
        llm_used=False,
        executive_summary=f"{posture}: {explanation}",
        buyer_explanation=explanation,
        sales_copy="Offer a paid bid-readiness review or assisted bid-pack service from this tender detail page.",
    )


def _extract_output_text(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("output_text"), str):
        return str(payload["output_text"])
    chunks: list[str] = []
    for item in payload.get("output", []) or []:
        for content in item.get("content", []) or []:
            text = content.get("text") if isinstance(content, dict) else ""
            if text:
                chunks.append(str(text))
    return "\n".join(chunks).strip()


def _compact_analysis(tender: Tender, company: Company, analysis: MatchAnalysis) -> dict[str, Any]:
    return {
        "tender": {
            "reference_number": tender.reference_number,
            "title": tender.title,
            "buyer_organisation": tender.buyer_organisation,
            "category": tender.product_category or tender.tender_category,
            "submission_deadline": tender.submission_deadline,
            "tender_value_inr": tender.tender_value_inr,
            "required_documents": tender.required_documents[:3000],
        },
        "company": {
            "name": company.name,
            "industry": company.industry,
            "annual_turnover_inr": company.annual_turnover_inr,
            "years_experience": company.years_experience,
            "certifications": company.certifications,
            "document_count": len(company.documents),
        },
        "readiness": {
            "score": analysis.score,
            "eligibility_status": analysis.eligibility_status,
            "deadline_risk": analysis.deadline_risk,
            "automation_summary": analysis.automation_summary,
            "red_flags": analysis.red_flags[:6],
            "top_requirements": [
                {
                    "id": item.requirement_id,
                    "requirement": item.requirement,
                    "status": item.status,
                    "risk": item.disqualification_risk,
                    "owner": item.owner,
                    "action": item.action_required,
                }
                for item in analysis.requirement_matrix[:10]
            ],
        },
    }


def _parse_llm_json(text: str) -> dict[str, Any]:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _call_openai(payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    request_payload = {
        "model": settings.openai_model,
        "instructions": (
            "You are an AI bid-readiness analyst embedded inside an existing tender platform. "
            "Return only compact JSON with keys: executive_summary, buyer_explanation, sales_copy, "
            "ai_confidence, review_required. Do not invent missing evidence or claim portal submission."
        ),
        "input": json.dumps(payload, ensure_ascii=True),
        "max_output_tokens": 700,
    }
    response = httpx.post(
        "https://api.openai.com/v1/responses",
        headers={
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json",
        },
        json=request_payload,
        timeout=settings.openai_timeout_seconds,
    )
    response.raise_for_status()
    text = _extract_output_text(response.json())
    return _parse_llm_json(text)


def build_ai_assist(tender: Tender, company: Company, analysis: MatchAnalysis, allow_llm: bool = False) -> AIAssistResult:
    base = _rule_summary(tender, company, analysis)
    settings = get_settings()
    if not allow_llm or not settings.openai_api_key.strip():
        return base

    try:
        llm = _call_openai(_compact_analysis(tender, company, analysis))
    except Exception:
        return AIAssistResult(
            analysis_mode="fallback_rules",
            ai_confidence=base.ai_confidence,
            review_required=base.review_required,
            llm_used=False,
            executive_summary=base.executive_summary,
            buyer_explanation=base.buyer_explanation,
            sales_copy=base.sales_copy,
        )

    return AIAssistResult(
        analysis_mode="llm_assisted",
        ai_confidence=max(0, min(100, int(llm.get("ai_confidence") or base.ai_confidence))),
        review_required=bool(llm.get("review_required", base.review_required)),
        llm_used=True,
        executive_summary=str(llm.get("executive_summary") or base.executive_summary)[:1200],
        buyer_explanation=str(llm.get("buyer_explanation") or base.buyer_explanation)[:1600],
        sales_copy=str(llm.get("sales_copy") or base.sales_copy)[:800],
    )
