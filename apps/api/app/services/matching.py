from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.models import Company, MatchReport, Tender


DOCUMENT_SYNONYMS = {
    "gst": {"gst", "gstr", "tax"},
    "pan": {"pan"},
    "emd": {"emd", "earnest", "rtgs", "neft"},
    "boq": {"boq", "price bid", "schedule of price"},
    "experience": {"experience", "work completion", "similar work"},
    "turnover": {"turnover", "financial statement", "profit", "loss"},
    "epfo": {"epf", "epfo"},
    "esic": {"esi", "esic"},
    "registration": {"registration", "enlistment", "license"},
    "affidavit": {"affidavit", "undertaking"},
    "solvency": {"solvency", "net worth"},
    "tender acceptance": {"tender acceptance", "acceptance letter"},
}


@dataclass
class DocumentMatch:
    required: str
    matched: bool
    weak: bool = False


def split_pipe(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*\|\s*", value or "") if part.strip()]


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def parse_inr(value: str) -> int:
    digits = re.sub(r"[^0-9]", "", value or "")
    return int(digits) if digits else 0


def classify_required_documents(tender: Tender) -> list[str]:
    raw_items = split_pipe(tender.required_documents) + split_pipe(tender.document_names)
    classes: list[str] = []
    for item in raw_items:
        text = normalize(item)
        for canonical, aliases in DOCUMENT_SYNONYMS.items():
            if any(alias in text for alias in aliases) and canonical not in classes:
                classes.append(canonical)
    return classes


def company_document_types(company: Company) -> set[str]:
    result: set[str] = set()
    for document in company.documents:
        text = normalize(f"{document.document_type} {document.file_name}")
        for canonical, aliases in DOCUMENT_SYNONYMS.items():
            if any(alias in text for alias in aliases):
                result.add(canonical)
    return result


def deadline_risk(submission_deadline: str) -> str:
    for fmt in ("%d-%b-%Y %I:%M %p", "%d-%b-%Y"):
        try:
            deadline = datetime.strptime(submission_deadline, fmt)
            days = (deadline - datetime.now()).days
            if days < 0:
                return "closed"
            if days <= 3:
                return "critical"
            if days <= 10:
                return "watch"
            return "healthy"
        except ValueError:
            continue
    return "unknown"


def build_match_report(tender: Tender, company: Company) -> MatchReport:
    required = classify_required_documents(tender)
    provided = company_document_types(company)
    matches = [
        DocumentMatch(required=item, matched=item in provided, weak=item in provided and item in {"turnover", "experience"})
        for item in required
    ]

    missing = [match.required for match in matches if not match.matched]
    weak = [match.required for match in matches if match.weak]
    tender_value = parse_inr(tender.tender_value_inr)
    turnover = parse_inr(company.annual_turnover_inr)

    score = 62
    if required:
        score += round((len(required) - len(missing)) / len(required) * 24)
    if company.industry and company.industry.lower() in normalize(tender.product_category + " " + tender.work_description):
        score += 6
    if turnover and tender_value and turnover >= tender_value:
        score += 5
    elif tender_value and turnover and turnover < tender_value:
        score -= 8
    if company.years_experience >= 3:
        score += 3
    if deadline_risk(tender.submission_deadline) in {"critical", "closed"}:
        score -= 10
    score = max(0, min(score, 100))

    if score >= 82 and not missing:
        status = "eligible"
    elif score >= 65:
        status = "review_required"
    else:
        status = "high_risk"

    strengths = []
    if provided:
        strengths.append(f"Verified vault documents cover {len(provided)} compliance categories.")
    if company.years_experience:
        strengths.append(f"{company.years_experience} years of stated operating experience.")
    if company.capabilities:
        strengths.append("Company capabilities are available for technical fit review.")

    recommendations = []
    if missing:
        recommendations.append("Upload or validate missing documents before bid submission.")
    if weak:
        recommendations.append("Human reviewer should inspect turnover/experience evidence for tender-specific thresholds.")
    if deadline_risk(tender.submission_deadline) in {"critical", "watch"}:
        recommendations.append("Prioritize bid pack creation due to deadline pressure.")
    if tender_value and turnover and turnover < tender_value:
        recommendations.append("Confirm turnover eligibility or consider consortium/subcontracting route if allowed.")
    if not recommendations:
        recommendations.append("Proceed to commercial review and final human approval.")

    provenance = [
        f"Tender source: {tender.source_portal}",
        f"Reference: {tender.reference_number}",
        f"Required document evidence: {tender.required_documents[:800] or tender.document_names[:800]}",
    ]

    return MatchReport(
        tender_id=tender.id,
        company_id=company.id,
        score=score,
        eligibility_status=status,
        deadline_risk=deadline_risk(tender.submission_deadline),
        missing_documents=" | ".join(missing),
        weak_documents=" | ".join(weak),
        strengths=" | ".join(strengths),
        recommendations=" | ".join(recommendations),
        source_provenance=" | ".join(provenance),
        model_version="rules-v1",
    )
