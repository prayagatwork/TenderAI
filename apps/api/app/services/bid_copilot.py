from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings
from app.models import Company, Tender
from app.services.matching import MatchAnalysis, analyze_match


@dataclass(frozen=True)
class CopilotEvidence:
    source_type: str
    label: str
    detail: str
    status: str


@dataclass(frozen=True)
class BidCopilotResult:
    answer: str
    confidence: int
    analysis_mode: str
    llm_used: bool
    review_required: bool
    evidence: list[CopilotEvidence]
    recommended_actions: list[str]
    suggested_questions: list[str]


SUGGESTED_QUESTIONS = [
    "Should we bid on this tender?",
    "What could disqualify us?",
    "Which documents are missing or weak?",
    "Build a 48-hour bid action plan.",
]


def _compact(value: str, limit: int = 420) -> str:
    text = re.sub(r"\s+", " ", value or "").strip()
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def _plain_text(value: str, limit: int) -> str:
    text = value.replace("**", "").replace("`", "")
    return _compact(text, limit)


def _question_intent(question: str) -> str:
    text = question.lower()
    if any(token in text for token in ("should we bid", "go or no", "go/no", "worth bidding", "bid or not")):
        return "decision"
    if any(token in text for token in ("disqual", "red flag", "blocker", "risk")):
        return "risk"
    if any(token in text for token in ("missing", "document", "evidence", "vault", "certificate")):
        return "evidence"
    if any(token in text for token in ("48-hour", "48 hour", "action plan", "next step", "what should", "priorit")):
        return "plan"
    if any(token in text for token in ("score", "why", "explain", "readiness")):
        return "score"
    if any(token in text for token in ("deadline", "time left", "late", "closing")):
        return "deadline"
    return "overview"


def _open_requirements(analysis: MatchAnalysis) -> list[Any]:
    return [
        item
        for item in analysis.requirement_matrix
        if item.status in {"missing", "weak", "unknown"} or item.disqualification_risk in {"high", "critical"}
    ]


def _rule_answer(tender: Tender, company: Company, question: str, analysis: MatchAnalysis) -> str:
    summary = analysis.automation_summary
    blockers = int(summary.get("critical_blockers", 0))
    missing_count = int(summary.get("missing_requirements", 0))
    review_count = int(summary.get("review_requirements", 0))
    open_requirements = _open_requirements(analysis)
    intent = _question_intent(question)

    if intent == "decision":
        if analysis.deadline_risk == "closed":
            verdict = "No-Go for this submission window"
        elif blockers:
            verdict = "Pause before committing bid cost"
        elif analysis.score >= 82 and not missing_count and not review_count:
            verdict = "Qualified Go, pending final human review"
        else:
            verdict = "Conditional Go"
        return (
            f"{verdict}. {company.name} currently scores {analysis.score}/100 against "
            f"{tender.reference_number or tender.title}. The evidence engine found {blockers} critical blocker(s), "
            f"{missing_count} missing requirement(s), and {review_count} item(s) needing review. "
            f"{summary.get('recommended_next_step', 'Review the evidence matrix before pricing the bid.')}"
        )

    if intent == "risk":
        risks = [item.requirement for item in open_requirements[:4]]
        risks.extend(flag for flag in analysis.red_flags if flag not in risks)
        if not risks:
            return (
                "No critical disqualification signal is visible in the currently extracted data. "
                "That is not a legal eligibility determination: confirm the official clauses, amendments, and uploaded evidence before submission."
            )
        return (
            f"The main disqualification exposure is: {'; '.join(risks[:5])}. "
            f"Treat these as gates, not scoring suggestions. Resolve the high-risk evidence first, then rerun readiness before commercial approval."
        )

    if intent == "evidence":
        if not open_requirements:
            return (
                f"The current vault maps to all extracted requirement categories for {tender.reference_number or tender.title}. "
                "Run a final document-by-document review for expiry, signatures, exact turnover periods, and tender-specific formats."
            )
        gaps = [
            f"{item.requirement} ({item.status.replace('_', ' ')})"
            for item in open_requirements[:6]
        ]
        return (
            f"The evidence gaps for {company.name} are: {'; '.join(gaps)}. "
            "Upload or replace the named evidence, validate it in the vault, and rerun the match so the decision uses the new files."
        )

    if intent == "plan":
        steps = [step.action for step in analysis.bid_plan[:5]]
        if not steps:
            steps = analysis.recommendations[:4]
        return (
            "Start with the bid gates in this order: "
            + " ".join(f"{index}. {step}" for index, step in enumerate(steps, start=1))
            + " Keep final portal submission under human approval."
        )

    if intent == "score":
        breakdown = ", ".join(
            f"{label.replace('_', ' ')} {value}"
            for label, value in analysis.score_breakdown.items()
        )
        return (
            f"The readiness score is {analysis.score}/100 ({analysis.eligibility_status.replace('_', ' ')}). "
            f"The current components are {breakdown}. The score is evidence-weighted; missing documents and explicit threshold failures matter more than profile completeness."
        )

    if intent == "deadline":
        return (
            f"Deadline risk is {analysis.deadline_risk}. The extracted submission deadline is "
            f"{tender.submission_deadline or 'not available'}, so the system recommends: "
            f"{summary.get('recommended_next_step', 'Confirm the official deadline and prioritize critical bid gates.')}"
        )

    return (
        f"{company.name} is currently {analysis.eligibility_status.replace('_', ' ')} for "
        f"{tender.reference_number or tender.title} with a readiness score of {analysis.score}/100. "
        f"There are {blockers} critical blocker(s), {missing_count} missing requirement(s), and {review_count} review item(s). "
        f"{summary.get('recommended_next_step', 'Open the evidence matrix and resolve the highest-risk item first.')}"
    )


def _recommended_actions(analysis: MatchAnalysis) -> list[str]:
    actions: list[str] = []
    for step in analysis.bid_plan:
        action = _compact(step.action, 280)
        if action and action not in actions:
            actions.append(action)
        if len(actions) >= 5:
            break
    for recommendation in analysis.recommendations:
        if len(actions) >= 5:
            break
        action = _compact(recommendation, 280)
        if action and action not in actions:
            actions.append(action)
    return actions


def _evidence(tender: Tender, company: Company, analysis: MatchAnalysis) -> list[CopilotEvidence]:
    summary = analysis.automation_summary
    blockers = int(summary.get("critical_blockers", 0))
    open_requirements = _open_requirements(analysis)
    verified = [document for document in company.documents if document.status == "verified"]
    vault_names = ", ".join(document.document_type for document in verified[:4]) or "No verified vault documents"
    requirement = open_requirements[0] if open_requirements else (analysis.requirement_matrix[0] if analysis.requirement_matrix else None)

    items = [
        CopilotEvidence(
            source_type="readiness",
            label="Readiness engine",
            detail=(
                f"Score {analysis.score}/100 · {blockers} critical blocker(s) · "
                f"{summary.get('missing_requirements', 0)} missing · {summary.get('review_requirements', 0)} review"
            ),
            status="risk" if blockers else "watch" if open_requirements else "positive",
        ),
        CopilotEvidence(
            source_type="tender",
            label=tender.reference_number or "Tender source",
            detail=_compact(
                tender.required_documents
                or tender.work_description
                or tender.document_names
                or "The source has limited extracted requirement detail."
            ),
            status="watch" if tender.data_quality_score < 82 else "neutral",
        ),
        CopilotEvidence(
            source_type="vault",
            label=f"{company.name} vault",
            detail=f"{len(verified)}/{len(company.documents)} documents verified. {vault_names}.",
            status="positive" if verified else "risk",
        ),
        CopilotEvidence(
            source_type="deadline",
            label="Submission window",
            detail=f"{tender.submission_deadline or 'Deadline not extracted'} · risk classified as {analysis.deadline_risk}.",
            status="risk" if analysis.deadline_risk in {"critical", "closed"} else "watch" if analysis.deadline_risk in {"watch", "unknown"} else "positive",
        ),
        CopilotEvidence(
            source_type="company",
            label="Bidder profile",
            detail=(
                f"{company.years_experience} years experience · turnover INR {company.annual_turnover_inr or 'not stated'} · "
                f"certifications {_compact(company.certifications, 220) or 'not stated'}."
            ),
            status="positive" if company.years_experience and company.annual_turnover_inr else "watch",
        ),
    ]
    if requirement:
        items.insert(
            2,
            CopilotEvidence(
                source_type="tender",
                label=requirement.requirement,
                detail=_compact(
                    f"{requirement.status.replace('_', ' ')} · {requirement.source_text}. "
                    f"Action: {requirement.action_required}",
                    520,
                ),
                status="risk" if requirement.status == "missing" else "watch" if requirement.status in {"weak", "unknown"} else "positive",
            ),
        )
    return items[:6]


def _extract_output_text(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("output_text"), str):
        return str(payload["output_text"])
    chunks: list[str] = []
    for item in payload.get("output", []) or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []) or []:
            if isinstance(content, dict) and content.get("text"):
                chunks.append(str(content["text"]))
    return "\n".join(chunks).strip()


def _call_openai(
    tender: Tender,
    company: Company,
    question: str,
    analysis: MatchAnalysis,
    base_answer: str,
    actions: list[str],
) -> dict[str, Any]:
    settings = get_settings()
    context = {
        "question": question,
        "tender": {
            "reference": tender.reference_number,
            "title": tender.title,
            "buyer": tender.buyer_organisation,
            "deadline": tender.submission_deadline,
            "scope": _compact(tender.work_description or tender.product_category, 1800),
            "requirements": _compact(tender.required_documents, 3200),
        },
        "company": {
            "name": company.name,
            "industry": company.industry,
            "experience_years": company.years_experience,
            "turnover_inr": company.annual_turnover_inr,
            "certifications": company.certifications,
            "vault_documents": [
                {
                    "type": document.document_type,
                    "status": document.status,
                    "confidence": document.confidence,
                }
                for document in company.documents[:30]
            ],
        },
        "readiness": {
            "score": analysis.score,
            "eligibility_status": analysis.eligibility_status,
            "deadline_risk": analysis.deadline_risk,
            "summary": analysis.automation_summary,
            "red_flags": analysis.red_flags[:8],
            "open_requirements": [
                {
                    "requirement": item.requirement,
                    "status": item.status,
                    "risk": item.disqualification_risk,
                    "action": item.action_required,
                }
                for item in _open_requirements(analysis)[:12]
            ],
            "deterministic_answer": base_answer,
            "deterministic_actions": actions,
        },
    }
    request_payload = {
        "model": settings.openai_model,
        "instructions": (
            "You are TenderAI Bid Copilot for a human bid manager. Answer the user's question using only the supplied "
            "tender, bidder, vault, and readiness facts. Be decisive but never invent evidence, legal eligibility, portal "
            "submission, or clause text. State uncertainty when source detail is missing. Keep the answer under 180 words. "
            "Use plain text without Markdown. Return only the requested JSON structure."
        ),
        "input": json.dumps(context, ensure_ascii=False),
        "max_output_tokens": 700,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "tenderai_bid_copilot",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "answer": {"type": "string"},
                        "recommended_actions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                    },
                    "required": ["answer", "recommended_actions"],
                    "additionalProperties": False,
                },
            }
        },
        "store": False,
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
    return json.loads(_extract_output_text(response.json()))


def build_bid_copilot(
    tender: Tender,
    company: Company,
    question: str,
    *,
    allow_llm: bool = True,
) -> BidCopilotResult:
    analysis = analyze_match(tender, company)
    answer = _rule_answer(tender, company, question, analysis)
    actions = _recommended_actions(analysis)
    evidence = _evidence(tender, company, analysis)
    confidence = max(0, min(100, int(analysis.automation_summary.get("automation_confidence", 0))))
    review_required = bool(_open_requirements(analysis) or analysis.red_flags)
    settings = get_settings()

    if not allow_llm or not settings.openai_api_key.strip():
        return BidCopilotResult(
            answer=answer,
            confidence=confidence,
            analysis_mode="grounded_rules",
            llm_used=False,
            review_required=review_required,
            evidence=evidence,
            recommended_actions=actions,
            suggested_questions=SUGGESTED_QUESTIONS,
        )

    try:
        payload = _call_openai(tender, company, question, analysis, answer, actions)
        llm_answer = _plain_text(str(payload.get("answer") or answer), 2400)
        llm_actions = [
            _plain_text(str(item), 280)
            for item in payload.get("recommended_actions", [])
            if str(item).strip()
        ][:5]
    except Exception:
        return BidCopilotResult(
            answer=answer,
            confidence=confidence,
            analysis_mode="fallback_rules",
            llm_used=False,
            review_required=review_required,
            evidence=evidence,
            recommended_actions=actions,
            suggested_questions=SUGGESTED_QUESTIONS,
        )

    return BidCopilotResult(
        answer=llm_answer or answer,
        confidence=confidence,
        analysis_mode="llm_assisted",
        llm_used=True,
        review_required=review_required,
        evidence=evidence,
        recommended_actions=llm_actions or actions,
        suggested_questions=SUGGESTED_QUESTIONS,
    )
