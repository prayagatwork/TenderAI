from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import Company, CompanyDocument, Tender
from app.services.matching import analyze_match


@dataclass(frozen=True)
class RfpDraft:
    draft: str
    evidence_used: list[str]
    assumptions: list[str]
    follow_up_actions: list[str]
    confidence: int


TECHNICAL_ACTIONS = {
    "civil": [
        "mobilize a site execution team with method statements approved before start",
        "maintain material, workmanship, and measurement records for buyer review",
        "track safety, quality, and progress through daily site reporting",
    ],
    "facility": [
        "deploy trained manpower against an approved shift and escalation plan",
        "monitor service levels through supervisor checks and exception reporting",
        "maintain statutory and attendance records for audit readiness",
    ],
    "e-commerce": [
        "operate through a documented order, fulfilment, and escalation workflow",
        "track SLA exceptions and share corrective actions with the buyer",
        "maintain transaction-level evidence for acceptance and payment review",
    ],
}


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def split_text(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*[|,]\s*", value or "") if part.strip()]


def matching_documents(question: str, documents: list[CompanyDocument]) -> list[CompanyDocument]:
    question_text = normalize(question)
    direct_tokens = {
        "gst": ["gst"],
        "pan": ["pan"],
        "epfo": ["epfo", "epf", "provident"],
        "esic": ["esic", "esi"],
        "turnover": ["turnover", "financial", "balance", "itr"],
        "experience": ["experience", "completion", "performance", "work order"],
        "emd": ["emd", "challan", "bid security", "demand draft"],
        "iso": ["iso", "quality"],
        "bank": ["bank", "cheque", "ifsc"],
    }
    selected: list[CompanyDocument] = []
    for canonical, tokens in direct_tokens.items():
        if not any(token in question_text for token in tokens + [canonical]):
            continue
        for document in documents:
            document_text = normalize(f"{document.document_type} {document.file_name}")
            if any(token in document_text for token in tokens + [canonical]) and document not in selected:
                selected.append(document)

    if selected:
        return selected[:6]

    verified = [document for document in documents if document.status == "verified"]
    return verified[:6]


def technical_actions_for_company(company: Company) -> list[str]:
    text = normalize(f"{company.industry} {company.capabilities}")
    for key, actions in TECHNICAL_ACTIONS.items():
        if key in text:
            return actions
    return [
        "assign an experienced execution owner for requirement interpretation and delivery tracking",
        "maintain buyer-facing progress, quality, and compliance records",
        "escalate deviations early with corrective-action evidence",
    ]


def tone_opening(tone: str, company: Company, tender: Tender) -> str:
    buyer = tender.buyer_organisation or "the buyer"
    if tone == "concise":
        return f"{company.name} can meet this requirement for {buyer} through a documented, evidence-backed delivery approach."
    if tone == "compliance":
        return f"{company.name} confirms that the response will be governed by the tender clauses, statutory records, and verifiable evidence available in the company document vault."
    if tone == "formal":
        return f"{company.name} respectfully submits the following response for {buyer}'s consideration."
    return f"{company.name} proposes a technically controlled and evidence-backed approach for {buyer}'s requirement."


def draft_rfp_response(tender: Tender, company: Company, question: str, tone: str = "technical") -> RfpDraft:
    analysis = analyze_match(tender, company)
    docs = matching_documents(question, company.documents)
    verified_docs = [document for document in docs if document.status == "verified"]
    evidence_used = [f"{document.document_type}: {document.file_name} ({document.status})" for document in docs]
    assumptions: list[str] = []
    if not question.strip():
        assumptions.append("No RFP question was provided; draft uses the tender scope and company profile.")
    if not verified_docs:
        assumptions.append("No verified vault document directly matched this question; evidence must be reviewed before submission.")
    if analysis.deadline_risk in {"critical", "closed"}:
        assumptions.append(f"Deadline risk is {analysis.deadline_risk}; final response should be reviewed before portal upload.")

    capabilities = company.capabilities or company.industry or "relevant project execution capability"
    certifications = split_text(company.certifications)
    requirement_context = tender.work_description or tender.product_category or tender.title
    action_lines = technical_actions_for_company(company)
    doc_lines = evidence_used or ["Evidence to be attached after reviewer confirmation."]
    blocker_count = int(analysis.automation_summary.get("critical_blockers", 0))

    draft_sections = [
        tone_opening(tone, company, tender),
        "",
        "Response:",
        f"We understand the requirement as: {question.strip() or requirement_context}.",
        f"Our relevant capability is based on {company.years_experience} years of experience, {capabilities}, and a current turnover profile of INR {company.annual_turnover_inr or 'not specified'}.",
    ]

    if certifications:
        draft_sections.append(f"The response is supported by current certifications/registrations including {', '.join(certifications[:6])}.")

    draft_sections.extend(
        [
            "",
            "Proposed execution approach:",
            *[f"- {action}." for action in action_lines],
            "",
            "Evidence to attach or reference:",
            *[f"- {item}" for item in doc_lines],
            "",
            "Compliance note:",
            f"This draft should be checked against the official tender document before upload. TenderAI currently detects {blocker_count} critical blocker(s) for this company-tender combination.",
        ]
    )

    follow_up_actions = [
        "Review the draft against exact RFP wording and page references.",
        "Attach only verified vault documents or replace weak/expired evidence.",
        "Have the technical bid owner approve final wording before portal upload.",
    ]
    if blocker_count:
        follow_up_actions.insert(0, "Resolve critical blockers before treating this response as submission-ready.")

    confidence = max(
        45,
        min(
            92,
            55
            + min(len(verified_docs), 5) * 6
            + (8 if company.capabilities else 0)
            + (6 if certifications else 0)
            - blocker_count * 4,
        ),
    )
    return RfpDraft(
        draft="\n".join(draft_sections),
        evidence_used=evidence_used,
        assumptions=assumptions,
        follow_up_actions=follow_up_actions,
        confidence=confidence,
    )
