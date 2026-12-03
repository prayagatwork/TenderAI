from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.models import Company, CompanyDocument, MatchReport, Tender
from app.services.clause_extraction import parse_inr_amount, parse_period


DOCUMENT_SYNONYMS = {
    "gst": {"gst", "gstr", "tax"},
    "pan": {"pan"},
    "emd": {"emd", "earnest", "rtgs", "neft", "bid security", "demand draft", "dd", "processing fee", "tender processing fee", "e tender processing fee"},
    "boq": {"boq", "price bid", "schedule of price"},
    "experience": {"experience", "work completion", "similar work", "past performance", "performance report", "completion certificate"},
    "turnover": {"turnover", "financial statement", "profit", "loss", "balance sheet", "itr", "income tax"},
    "epfo": {"epf", "epfo", "provident"},
    "esic": {"esi", "esic", "insurance"},
    "registration": {"registration", "enlistment", "license", "licence", "certificate of incorporation"},
    "affidavit": {"affidavit", "undertaking", "declaration"},
    "solvency": {"solvency", "net worth", "banker certificate", "bank certificate"},
    "tender acceptance": {"tender acceptance", "acceptance letter", "annexure acceptance"},
    "msme": {"msme", "udyam", "ssi", "small scale"},
    "iso": {"iso", "quality management"},
    "dsc": {"dsc", "digital signature", "class iii", "class 3"},
    "bank": {"bank", "cancel cheque", "cancelled cheque", "ifsc", "account details"},
    "authorization": {"authorization", "authorisation", "power of attorney", "poa", "board resolution"},
    "integrity pact": {"integrity pact", "pre contract integrity"},
    "blacklisting": {"blacklisted", "blacklisting", "debarred", "non blacklisting"},
    "oem authorization": {"oem", "maf", "manufacturer authorization", "manufacturer authorisation"},
    "labour license": {"labour license", "labor license", "contract labour", "clra"},
}

REQUIREMENT_LABELS = {
    "gst": "GST registration",
    "pan": "PAN card",
    "emd": "EMD / bid security proof",
    "boq": "BOQ / price bid",
    "experience": "Similar work experience evidence",
    "turnover": "Turnover / audited financial evidence",
    "epfo": "EPFO registration",
    "esic": "ESIC registration",
    "registration": "Business registration / license",
    "affidavit": "Affidavit / undertaking",
    "solvency": "Solvency / net worth evidence",
    "tender acceptance": "Tender acceptance letter",
    "msme": "MSME / Udyam certificate",
    "iso": "ISO / quality certification",
    "dsc": "Digital signature certificate",
    "bank": "Bank details / cancelled cheque",
    "authorization": "Authorization / power of attorney",
    "integrity pact": "Integrity pact",
    "blacklisting": "Non-blacklisting declaration",
    "oem authorization": "OEM authorization / MAF",
    "labour license": "Labour license / CLRA evidence",
}

CRITICAL_REQUIREMENT_TYPES = {
    "document_pack",
    "financial_turnover",
    "emd_tender_fee",
    "technical_eligibility",
    "statutory_registration",
}

INFORMATIONAL_REQUIREMENT_PATTERNS = (
    "designed developed and hosted",
    "national informatics centre",
    "notice inviting tender",
    "tender notice",
    "tendernotice",
    "nit for ",
    "enq for ",
    "document download sale start date",
    "document download sale end date",
    "bid submission start date",
    "bid submission end date",
    "independent external monitor",
    "independent external monitors",
    "as per nit",
    "documents to be uploaded as applicable",
)

DOCUMENT_NAME_REQUIREMENT_CLASSES = {"boq"}


@dataclass
class DocumentMatch:
    required: str
    status: str
    matched_document: str = ""
    document_status: str = ""
    confidence: int = 0
    reason: str = ""


@dataclass
class TenderRequirement:
    requirement_id: str
    requirement_type: str
    label: str
    source_text: str
    source_field: str
    severity: str
    canonical_document: str = ""
    threshold_inr: int = 0
    period: str = ""
    evidence_needed: tuple[str, ...] = ()


@dataclass
class RequirementAssessment:
    requirement_id: str
    requirement_type: str
    requirement: str
    source_text: str
    source_field: str
    severity: str
    status: str
    threshold_inr: int = 0
    period: str = ""
    evidence_needed: tuple[str, ...] = ()
    matched_document: str = ""
    document_status: str = ""
    confidence: int = 0
    action_required: str = ""
    owner: str = ""
    disqualification_risk: str = ""


@dataclass
class BidPlanStep:
    step_id: str
    priority: str
    owner: str
    status: str
    action: str
    reason: str


@dataclass
class BidPackItem:
    requirement_id: str
    document_name: str
    source: str
    readiness: str
    action_required: str


@dataclass
class MatchAnalysis:
    score: int
    eligibility_status: str
    deadline_risk: str
    missing_documents: list[str]
    weak_documents: list[str]
    strengths: list[str]
    recommendations: list[str]
    provenance: list[str]
    score_breakdown: dict[str, int]
    evidence_matrix: list[DocumentMatch]
    score_rationale: list[str]
    requirement_matrix: list[RequirementAssessment]
    bid_plan: list[BidPlanStep]
    bid_pack_manifest: list[BidPackItem]
    automation_summary: dict[str, int | str]
    red_flags: list[str]


def split_pipe(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*\|\s*", value or "") if part.strip()]


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def alias_matches(text: str, alias: str) -> bool:
    normalized_alias = normalize(alias)
    if not normalized_alias:
        return False
    if " " not in normalized_alias and len(normalized_alias) <= 3:
        return normalized_alias in set(text.split())
    return normalized_alias in text


def any_alias_matches(text: str, aliases: set[str]) -> bool:
    return any(alias_matches(text, alias) for alias in aliases)


def slug(value: str) -> str:
    normalized = normalize(value).replace(" ", "_")
    return normalized[:40] or "requirement"


def parse_inr(value: str) -> int:
    text = (value or "").strip()
    if not text:
        return 0
    parsed = parse_inr_amount(text)
    if parsed:
        return parsed
    plain = re.sub(r"[₹,\s]", "", text)
    if re.fullmatch(r"[0-9]+(?:\.0+)?", plain):
        return int(float(plain))
    return 0


def classify_required_documents(tender: Tender) -> list[str]:
    raw_items = split_pipe(tender.required_documents) + split_pipe(tender.document_names)
    classes: list[str] = []
    for item in raw_items:
        text = normalize(item)
        for canonical, aliases in DOCUMENT_SYNONYMS.items():
            if any_alias_matches(text, aliases) and canonical not in classes:
                classes.append(canonical)
    return classes


def detect_document_class(value: str) -> str:
    text = normalize(value)
    for canonical, aliases in DOCUMENT_SYNONYMS.items():
        if any_alias_matches(text, aliases):
            return canonical
    return ""


def is_informational_requirement_item(value: str, canonical_document: str, source_field: str) -> bool:
    text = normalize(value)
    if not text:
        return True
    if text in {"pdf", "xls", "xlsx", "doc", "docx", "nit", "enq", "tender document", "tender documents"}:
        return True
    if text in {"remarks", "na", "n a", "not applicable"}:
        return True
    if source_field == "document_names" and canonical_document not in DOCUMENT_NAME_REQUIREMENT_CLASSES:
        return True
    if canonical_document:
        return False
    if any(pattern in text for pattern in INFORMATIONAL_REQUIREMENT_PATTERNS):
        return True
    if re.fullmatch(r"[a-z_ -]*\d* (pdf|xls|xlsx|doc|docx)", text):
        return True
    return False


def requirement_id(prefix: str, index: int, label: str) -> str:
    return f"{prefix.upper()}-{index:03d}-{slug(label)[:24]}"


def requirement_severity(requirement_type: str, canonical: str = "") -> str:
    if requirement_type in CRITICAL_REQUIREMENT_TYPES:
        return "critical"
    if canonical in {"gst", "pan", "emd", "turnover", "experience", "boq"}:
        return "critical"
    return "secondary"


def add_requirement(
    requirements: list[TenderRequirement],
    seen: set[tuple[str, str]],
    *,
    requirement_type: str,
    label: str,
    source_text: str,
    source_field: str,
    canonical_document: str = "",
    threshold_inr: int = 0,
    period: str = "",
    evidence_needed: tuple[str, ...] = (),
) -> None:
    value = source_text.strip()
    if not value:
        return
    key = (requirement_type, canonical_document or normalize(label or value)[:80])
    if key in seen:
        return
    seen.add(key)
    requirements.append(
        TenderRequirement(
            requirement_id=requirement_id(requirement_type[:3], len(requirements) + 1, canonical_document or label),
            requirement_type=requirement_type,
            label=label,
            source_text=value[:700],
            source_field=source_field,
            severity=requirement_severity(requirement_type, canonical_document),
            canonical_document=canonical_document,
            threshold_inr=threshold_inr or parse_inr_amount(value),
            period=period or parse_period(value),
            evidence_needed=evidence_needed,
        )
    )


def extract_tender_requirements(tender: Tender) -> list[TenderRequirement]:
    requirements: list[TenderRequirement] = []
    seen: set[tuple[str, str]] = set()

    if tender.work_description or tender.product_category or tender.title:
        add_requirement(
            requirements,
            seen,
            requirement_type="technical_eligibility",
            label="Technical scope fit",
            source_text=tender.work_description or tender.product_category or tender.title,
            source_field="work_description",
        )

    if tender.emd_amount_inr or tender.tender_fee_inr:
        fee_text = " | ".join(
            part
            for part in [
                f"EMD amount: {tender.emd_amount_inr}" if tender.emd_amount_inr else "",
                f"Tender fee: {tender.tender_fee_inr}" if tender.tender_fee_inr else "",
            ]
            if part
        )
        add_requirement(
            requirements,
            seen,
            requirement_type="emd_tender_fee",
            label="Fee and bid security readiness",
            source_text=fee_text,
            source_field="emd_amount_inr,tender_fee_inr",
            canonical_document="emd",
        )

    document_items = [
        (item, "required_documents")
        for item in split_pipe(tender.required_documents)
    ] + [
        (item, "document_names")
        for item in split_pipe(tender.document_names)
    ]
    for item, source_field in document_items[:40]:
        canonical = detect_document_class(item)
        if is_informational_requirement_item(item, canonical, source_field):
            continue
        if canonical == "turnover":
            requirement_type = "financial_turnover"
            label = "Turnover threshold" if parse_inr_amount(item) else REQUIREMENT_LABELS[canonical]
        elif canonical == "experience":
            requirement_type = "technical_eligibility"
            label = "Similar work threshold" if parse_inr_amount(item) else REQUIREMENT_LABELS[canonical]
        elif canonical == "emd":
            requirement_type = "emd_tender_fee"
            label = REQUIREMENT_LABELS[canonical]
        else:
            requirement_type = "document_pack"
            label = REQUIREMENT_LABELS.get(canonical, item)
        add_requirement(
            requirements,
            seen,
            requirement_type=requirement_type,
            label=label,
            source_text=item,
            source_field=source_field,
            canonical_document=canonical,
        )

    combined_text = " | ".join(
        part
        for part in [
            tender.title,
            tender.product_category,
            tender.work_description,
            tender.required_documents,
            tender.document_names,
        ]
        if part
    )
    combined = normalize(combined_text)
    for canonical, aliases in DOCUMENT_SYNONYMS.items():
        if canonical in {requirement.canonical_document for requirement in requirements}:
            continue
        if any_alias_matches(combined, aliases):
            req_type = "statutory_registration" if canonical in {"gst", "pan", "epfo", "esic", "registration", "msme", "dsc"} else "document_pack"
            add_requirement(
                requirements,
                seen,
                requirement_type=req_type,
                label=REQUIREMENT_LABELS.get(canonical, canonical),
                source_text=REQUIREMENT_LABELS.get(canonical, canonical),
                source_field="inferred_from_tender_text",
                canonical_document=canonical,
            )

    if re.search(r"\b(joint venture|consortium|jv)\b", combined_text, flags=re.IGNORECASE):
        add_requirement(
            requirements,
            seen,
            requirement_type="joint_venture",
            label="JV / consortium clause",
            source_text="JV or consortium clause detected in tender text.",
            source_field="work_description,required_documents,document_names",
        )

    return requirements


def company_document_types(company: Company) -> set[str]:
    result: set[str] = set()
    for document in company.documents:
        text = normalize(f"{document.document_type} {document.file_name}")
        for canonical, aliases in DOCUMENT_SYNONYMS.items():
            if any_alias_matches(text, aliases):
                result.add(canonical)
    return result


def document_classes(document: CompanyDocument) -> set[str]:
    text = normalize(f"{document.document_type} {document.file_name}")
    result: set[str] = set()
    for canonical, aliases in DOCUMENT_SYNONYMS.items():
        if any_alias_matches(text, aliases):
            result.add(canonical)
    return result


def evidence_for_requirement(requirement: str, company: Company) -> DocumentMatch:
    matching_documents = [document for document in company.documents if requirement in document_classes(document)]
    if not matching_documents:
        return DocumentMatch(
            required=requirement,
            status="missing",
            reason="No vault document maps to this required evidence category.",
        )

    document = max(matching_documents, key=lambda item: item.confidence)
    confidence = round((document.confidence or 0) * 100)
    document_label = f"{document.document_type}: {document.file_name}"
    if document.status == "expired":
        return DocumentMatch(
            required=requirement,
            status="missing",
            matched_document=document_label,
            document_status=document.status,
            confidence=confidence,
            reason="Mapped vault document is expired and cannot be treated as bid-ready.",
        )
    if document.status != "verified":
        return DocumentMatch(
            required=requirement,
            status="weak",
            matched_document=document_label,
            document_status=document.status,
            confidence=confidence,
            reason="Mapped vault document exists but needs human review before bid submission.",
        )
    if confidence < 85:
        return DocumentMatch(
            required=requirement,
            status="weak",
            matched_document=document_label,
            document_status=document.status,
            confidence=confidence,
            reason="Mapped vault document is verified but has low extraction confidence.",
        )
    if requirement in {"turnover", "experience"}:
        return DocumentMatch(
            required=requirement,
            status="weak",
            matched_document=document_label,
            document_status=document.status,
            confidence=confidence,
            reason="Mapped evidence exists, but tender-specific threshold must be verified by a reviewer.",
        )
    return DocumentMatch(
        required=requirement,
        status="matched",
        matched_document=document_label,
        document_status=document.status,
        confidence=confidence,
        reason="Verified vault document maps to the tender requirement category.",
    )


def document_match_for_requirement(requirement: TenderRequirement, company: Company) -> DocumentMatch:
    if requirement.canonical_document:
        return evidence_for_requirement(requirement.canonical_document, company)

    if requirement.requirement_type == "technical_eligibility":
        capability_text = normalize(f"{company.industry} {company.capabilities} {company.certifications}")
        tender_text = normalize(requirement.source_text)
        tender_tokens = {token for token in tender_text.split() if len(token) >= 5}
        overlap = sorted(token for token in tender_tokens if token in capability_text)
        if overlap and company.years_experience >= 3:
            return DocumentMatch(
                required=requirement.label,
                status="weak",
                matched_document="Company profile metadata",
                document_status="profile",
                confidence=min(88, 55 + len(overlap) * 6),
                reason="Company profile appears relevant, but technical eligibility needs full-clause human review.",
            )
        return DocumentMatch(
            required=requirement.label,
            status="weak",
            matched_document="",
            document_status="profile",
            confidence=35,
            reason="Technical fit cannot be proven from vault metadata alone.",
        )

    return DocumentMatch(
        required=requirement.label,
        status="weak",
        matched_document="",
        document_status="needs_review",
        confidence=30,
        reason="Requirement needs human interpretation against the full tender document.",
    )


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


def assessment_owner(requirement_type: str, canonical_document: str = "") -> str:
    if requirement_type == "financial_turnover" or canonical_document in {"turnover", "solvency", "bank", "emd"}:
        return "Finance"
    if requirement_type in {"technical_eligibility", "joint_venture"} or canonical_document in {"experience", "oem authorization"}:
        return "Technical Bid"
    if canonical_document in {"gst", "pan", "epfo", "esic", "registration", "msme", "iso", "labour license", "dsc"}:
        return "Compliance"
    return "Bid Desk"


def action_for_assessment(requirement: TenderRequirement, match: DocumentMatch, tender: Tender, company: Company) -> str:
    if requirement.requirement_type == "financial_turnover":
        tender_value = requirement.threshold_inr or parse_inr(tender.tender_value_inr)
        turnover = parse_inr(company.annual_turnover_inr)
        if tender_value and turnover and turnover < tender_value:
            return "Escalate financial eligibility: company turnover is below the extracted tender threshold; confirm JV/consortium route if allowed."
        if turnover:
            return "Attach CA-backed turnover/audited financial evidence and verify tender-specific threshold."
        return "Add annual turnover metadata and audited financial evidence before bid decision."
    if requirement.requirement_type == "emd_tender_fee":
        if match.status == "matched":
            return "Prepare payment proof or bid-security instrument for portal upload."
        return "Confirm EMD/tender fee exemption or arrange payment instrument before submission."
    if match.status == "matched":
        return "Keep this evidence in the bid pack and verify portal file-size/signature rules."
    if match.status == "weak":
        return "Reviewer must validate or replace this evidence before final bid submission."
    return "Upload, compile, or request this evidence before the bid can be treated as ready."


def risk_label(requirement: TenderRequirement, match: DocumentMatch) -> str:
    if requirement.severity == "critical" and match.status == "missing":
        return "critical_blocker"
    if requirement.severity == "critical" and match.status == "weak":
        return "review_blocker"
    if match.status == "missing":
        return "secondary_gap"
    return "controlled"


def build_requirement_assessments(tender: Tender, company: Company) -> list[RequirementAssessment]:
    assessments: list[RequirementAssessment] = []
    for requirement in extract_tender_requirements(tender):
        match = document_match_for_requirement(requirement, company)
        disqualification_risk = risk_label(requirement, match)
        if requirement.requirement_type == "financial_turnover" and requirement.threshold_inr:
            turnover = parse_inr(company.annual_turnover_inr)
            if turnover and turnover < requirement.threshold_inr:
                disqualification_risk = "critical_blocker"
        assessments.append(
            RequirementAssessment(
                requirement_id=requirement.requirement_id,
                requirement_type=requirement.requirement_type,
                requirement=requirement.label,
                source_text=requirement.source_text,
                source_field=requirement.source_field,
                severity=requirement.severity,
                status=match.status,
                threshold_inr=requirement.threshold_inr,
                period=requirement.period,
                evidence_needed=requirement.evidence_needed,
                matched_document=match.matched_document,
                document_status=match.document_status,
                confidence=match.confidence,
                action_required=action_for_assessment(requirement, match, tender, company),
                owner=assessment_owner(requirement.requirement_type, requirement.canonical_document),
                disqualification_risk=disqualification_risk,
            )
        )
    return assessments


def build_bid_pack_manifest(assessments: list[RequirementAssessment]) -> list[BidPackItem]:
    manifest: list[BidPackItem] = []
    for item in assessments:
        if item.status == "matched":
            source = "vault"
            readiness = "ready"
            document_name = item.matched_document
        elif item.status == "weak":
            source = "vault" if item.matched_document else "manual_compilation"
            readiness = "needs_review"
            document_name = item.matched_document or item.requirement
        else:
            source = "manual_compilation"
            readiness = "missing"
            document_name = item.requirement
        manifest.append(
            BidPackItem(
                requirement_id=item.requirement_id,
                document_name=document_name,
                source=source,
                readiness=readiness,
                action_required=item.action_required,
            )
        )
    return manifest


def build_bid_plan(assessments: list[RequirementAssessment], risk: str, tender: Tender) -> list[BidPlanStep]:
    steps: list[BidPlanStep] = []
    priority_rank = {"missing": "P0", "weak": "P1", "matched": "P2"}
    status_map = {"missing": "blocked", "weak": "needs_review", "matched": "ready"}
    for item in assessments:
        if item.status == "matched" and item.severity != "critical":
            continue
        steps.append(
            BidPlanStep(
                step_id=f"STEP-{len(steps) + 1:03d}",
                priority=priority_rank.get(item.status, "P1"),
                owner=item.owner,
                status=status_map.get(item.status, "needs_review"),
                action=item.action_required,
                reason=f"{item.requirement_id}: {item.requirement} ({item.disqualification_risk})",
            )
        )

    if risk in {"critical", "watch", "closed"}:
        steps.insert(
            0,
            BidPlanStep(
                step_id="STEP-000",
                priority="P0" if risk in {"critical", "closed"} else "P1",
                owner="Bid Manager",
                status="blocked" if risk == "closed" else "needs_review",
                action="Confirm submission feasibility against the official portal clock before starting bid-pack work.",
                reason=f"Deadline risk is {risk}; submission deadline: {tender.submission_deadline or 'unknown'}.",
            ),
        )

    return steps[:12]


def build_red_flags(
    tender: Tender,
    company: Company,
    risk: str,
    assessments: list[RequirementAssessment],
) -> list[str]:
    flags: list[str] = []
    if risk == "closed":
        flags.append("Tender appears closed based on the parsed submission deadline.")
    elif risk == "critical":
        flags.append("Submission deadline is within 3 days; bid-pack work needs immediate owner assignment.")
    if tender.data_quality_score < 58:
        flags.append("Tender data quality is listing-only/low; run detail extraction or official portal review before relying on the report.")
    if not (tender.required_documents or tender.document_names):
        flags.append("No explicit document requirements were extracted from the tender source.")
    if not tender.document_links:
        flags.append("Tender source document links are not available in structured data.")
    turnover = parse_inr(company.annual_turnover_inr)
    extracted_turnover_thresholds = [
        item.threshold_inr
        for item in assessments
        if item.requirement_type == "financial_turnover" and item.threshold_inr
    ]
    if turnover and extracted_turnover_thresholds:
        highest_threshold = max(extracted_turnover_thresholds)
        if turnover < highest_threshold:
            flags.append(
                f"Company turnover is below extracted turnover threshold: required INR {highest_threshold}, available INR {turnover}."
            )
    critical_missing = [item.requirement for item in assessments if item.disqualification_risk == "critical_blocker"]
    if critical_missing:
        flags.append(f"Critical missing evidence: {', '.join(critical_missing[:5])}.")
    expired = [item.requirement for item in assessments if item.document_status == "expired"]
    if expired:
        flags.append(f"Expired mapped evidence detected: {', '.join(expired[:5])}.")
    return flags


def build_automation_summary(
    tender: Tender,
    assessments: list[RequirementAssessment],
    risk: str,
    red_flags: list[str],
) -> dict[str, int | str]:
    total = len(assessments)
    ready = sum(1 for item in assessments if item.status == "matched")
    review = sum(1 for item in assessments if item.status == "weak")
    missing = sum(1 for item in assessments if item.status == "missing")
    critical_blockers = sum(1 for item in assessments if item.disqualification_risk == "critical_blocker")
    if total:
        coverage = round((ready * 100 + review * 45) / total)
    else:
        coverage = 0
    automation_confidence = max(
        0,
        min(
            98,
            round(tender.data_quality_score * 0.45 + coverage * 0.45 + (10 if not red_flags else max(0, 10 - len(red_flags) * 2))),
        ),
    )
    if risk == "closed":
        next_step = "Do not pursue until the official portal confirms the tender is still open."
    elif critical_blockers:
        next_step = "Resolve critical missing evidence before commercial pricing."
    elif review:
        next_step = "Assign reviewer owners for weak evidence and tender-specific thresholds."
    elif total:
        next_step = "Move to commercial review and portal handoff."
    else:
        next_step = "Run detail extraction; no structured requirements are available yet."

    estimated_prep_saved_minutes = min(240, ready * 12 + review * 5 + (20 if total else 0))
    estimated_review_remaining_minutes = min(360, missing * 18 + review * 12 + len(red_flags) * 8 + (25 if total else 45))
    return {
        "total_requirements": total,
        "ready_requirements": ready,
        "review_requirements": review,
        "missing_requirements": missing,
        "critical_blockers": critical_blockers,
        "automation_confidence": automation_confidence,
        "estimated_prep_saved_minutes": estimated_prep_saved_minutes,
        "estimated_review_remaining_minutes": estimated_review_remaining_minutes,
        "recommended_next_step": next_step,
    }


def analyze_match(tender: Tender, company: Company) -> MatchAnalysis:
    required = classify_required_documents(tender)
    provided = company_document_types(company)
    evidence = [evidence_for_requirement(item, company) for item in required]

    missing = [match.required for match in evidence if match.status == "missing"]
    weak = [match.required for match in evidence if match.status == "weak"]
    turnover = parse_inr(company.annual_turnover_inr)
    risk = deadline_risk(tender.submission_deadline)
    requirement_matrix = build_requirement_assessments(tender, company)
    red_flags = build_red_flags(tender, company, risk, requirement_matrix)
    bid_plan = build_bid_plan(requirement_matrix, risk, tender)
    bid_pack_manifest = build_bid_pack_manifest(requirement_matrix)
    automation_summary = build_automation_summary(tender, requirement_matrix, risk, red_flags)

    if required:
        matched_count = sum(1 for item in evidence if item.status == "matched")
        weak_count = sum(1 for item in evidence if item.status == "weak")
        document_score = round((matched_count * 38 + weak_count * 20) / len(required))
    else:
        document_score = 10

    turnover_thresholds = [
        item.threshold_inr
        for item in requirement_matrix
        if item.requirement_type == "financial_turnover" and item.threshold_inr
    ]
    explicit_turnover_threshold = max(turnover_thresholds, default=0)
    financial_score = 8
    if explicit_turnover_threshold and turnover >= explicit_turnover_threshold:
        financial_score = 18
    elif explicit_turnover_threshold and turnover and turnover < explicit_turnover_threshold:
        financial_score = 2
    elif explicit_turnover_threshold:
        financial_score = 4
    elif turnover:
        financial_score = 12

    profile_score = 0
    tender_profile_text = normalize(f"{tender.product_category or ''} {tender.work_description or ''}")
    if company.industry and company.industry.lower() in tender_profile_text:
        profile_score += 7
    if company.years_experience >= 3:
        profile_score += 6
    if company.certifications:
        profile_score += 5

    deadline_score = {"healthy": 14, "watch": 9, "critical": 3, "closed": 0, "unknown": 7}[risk]
    source_quality_score = round((getattr(tender, "data_quality_score", 0) or 0) * 0.12)

    score_breakdown = {
        "document_coverage": min(document_score, 38),
        "financial_fit": financial_score,
        "company_profile": min(profile_score, 18),
        "deadline_window": deadline_score,
        "source_quality": source_quality_score,
    }
    score = max(0, min(sum(score_breakdown.values()), 100))

    if score >= 82 and not missing and not weak and required:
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
    if not required:
        recommendations.append("Run tender detail extraction or inspect source documents; required document evidence is not available yet.")
    if missing:
        recommendations.append("Upload or validate missing documents before bid submission.")
    if weak:
        recommendations.append("Human reviewer should inspect turnover/experience evidence for tender-specific thresholds.")
    if risk in {"critical", "watch"}:
        recommendations.append("Prioritize bid pack creation due to deadline pressure.")
    if explicit_turnover_threshold and turnover and turnover < explicit_turnover_threshold:
        recommendations.append("Confirm the extracted turnover eligibility clause or consider a consortium route if the tender permits one.")
    if not recommendations:
        recommendations.append("Proceed to commercial review and final human approval.")

    provenance = [
        f"Tender source: {tender.source_portal}",
        f"Reference: {tender.reference_number}",
        f"Required document evidence: {tender.required_documents[:800] or tender.document_names[:800]}",
    ]

    score_rationale = [
        f"Document coverage contributes {score_breakdown['document_coverage']}/38 from {len(required)} extracted requirement categories.",
        f"Financial fit contributes {score_breakdown['financial_fit']}/18 using only explicit extracted turnover thresholds where available.",
        f"Company profile contributes {score_breakdown['company_profile']}/18 from industry, experience, and certifications.",
        f"Deadline window contributes {score_breakdown['deadline_window']}/14 with risk classified as {risk}.",
        f"Source quality contributes {score_breakdown['source_quality']}/12 from extracted tender field coverage.",
    ]

    return MatchAnalysis(
        score=score,
        eligibility_status=status,
        deadline_risk=risk,
        missing_documents=missing,
        weak_documents=weak,
        strengths=strengths,
        recommendations=recommendations,
        provenance=provenance,
        score_breakdown=score_breakdown,
        evidence_matrix=evidence,
        score_rationale=score_rationale,
        requirement_matrix=requirement_matrix,
        bid_plan=bid_plan,
        bid_pack_manifest=bid_pack_manifest,
        automation_summary=automation_summary,
        red_flags=red_flags,
    )


def build_match_report(tender: Tender, company: Company) -> MatchReport:
    analysis = analyze_match(tender, company)
    return MatchReport(
        tender_id=tender.id,
        company_id=company.id,
        score=analysis.score,
        eligibility_status=analysis.eligibility_status,
        deadline_risk=analysis.deadline_risk,
        missing_documents=" | ".join(analysis.missing_documents),
        weak_documents=" | ".join(analysis.weak_documents),
        strengths=" | ".join(analysis.strengths),
        recommendations=" | ".join(analysis.recommendations),
        source_provenance=" | ".join(analysis.provenance),
        model_version="hybrid-v1-bid-readiness",
    )
