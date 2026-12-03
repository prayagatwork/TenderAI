from __future__ import annotations

import re

from app.models import Company, CompanyDocument, Tender
from app.schemas.dtos import (
    ComplianceMappingRowOut,
    ComplianceRequirementOut,
    ExecutiveSummaryOut,
    GapMatrixRowOut,
    PortalDocumentManifestRowOut,
    PortalHandoffPackageDetailsOut,
    PortalHandoffPackageOut,
)
from app.services.matching import build_match_report, parse_inr, split_pipe
from app.services.prompt_contract import PROMPT_VERSION


DOCUMENT_ALIASES = {
    "gst": {"gst", "tax"},
    "pan": {"pan"},
    "emd": {"emd", "earnest", "challan", "rtgs", "neft", "demand draft"},
    "boq": {"boq", "price bid", "schedule of price"},
    "experience": {"experience", "similar work", "performance", "completion"},
    "turnover": {"turnover", "financial statement", "profit", "loss", "net worth", "solvency"},
    "epfo": {"epf", "epfo", "provident"},
    "esic": {"esi", "esic"},
    "registration": {"registration", "enlistment", "license"},
    "affidavit": {"affidavit", "undertaking"},
    "tender acceptance": {"acceptance"},
}


def normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def source_ref(field_name: str) -> str:
    return f"scraped_field:{field_name}; page_reference_unavailable"


def requirement_id(prefix: str, index: int) -> str:
    return f"{prefix.upper()}-{index:03d}"


def add_requirement(
    requirements: list[ComplianceRequirementOut],
    *,
    prefix: str,
    requirement_type: str,
    source_text: str,
    field_name: str,
    severity: str,
) -> None:
    value = source_text.strip()
    if not value:
        return
    requirements.append(
        ComplianceRequirementOut(
            requirement_id=requirement_id(prefix, len(requirements) + 1),
            requirement_type=requirement_type,
            source_text_verbatim=value,
            page_reference=source_ref(field_name),
            severity_level=severity,
        )
    )


def decompose_tender_requirements(tender: Tender) -> tuple[list[ComplianceRequirementOut], list[str]]:
    requirements: list[ComplianceRequirementOut] = []
    anomalies: list[str] = []

    add_requirement(
        requirements,
        prefix="tech",
        requirement_type="technical_eligibility",
        source_text=tender.work_description or tender.product_category or tender.title,
        field_name="work_description",
        severity="Critical",
    )

    if tender.tender_value_inr:
        add_requirement(
            requirements,
            prefix="fin",
            requirement_type="financial_turnover",
            source_text=f"Tender value: {tender.tender_value_inr}",
            field_name="tender_value_inr",
            severity="Critical",
        )
    else:
        anomalies.append("Tender value was not available in the scraped payload; financial eligibility needs human verification.")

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
            prefix="fee",
            requirement_type="emd_tender_fee",
            source_text=fee_text,
            field_name="emd_amount_inr,tender_fee_inr",
            severity="Critical",
        )

    combined_text = " | ".join(
        part
        for part in [tender.work_description, tender.required_documents, tender.document_names]
        if part
    )
    if re.search(r"\b(joint venture|consortium|jv)\b", combined_text, flags=re.IGNORECASE):
        add_requirement(
            requirements,
            prefix="jv",
            requirement_type="joint_venture",
            source_text=combined_text,
            field_name="work_description,required_documents,document_names",
            severity="Critical",
        )
    else:
        anomalies.append("No joint venture or consortium clause was detected in structured scraped fields; verify the full tender document.")

    document_items = split_pipe(tender.required_documents) or split_pipe(tender.document_names)
    for index, item in enumerate(document_items[:30], start=1):
        requirements.append(
            ComplianceRequirementOut(
                requirement_id=f"DOC-{index:03d}",
                requirement_type="document_pack",
                source_text_verbatim=item,
                page_reference=source_ref("required_documents" if tender.required_documents else "document_names"),
                severity_level="Critical",
            )
        )

    if not document_items:
        anomalies.append("No explicit document pack was extracted; run tender detail extraction or inspect source documents.")

    return requirements, anomalies


def find_document_match(requirement_text: str, documents: list[CompanyDocument]) -> CompanyDocument | None:
    requirement = normalize(requirement_text)
    matched_aliases = [
        aliases
        for aliases in DOCUMENT_ALIASES.values()
        if any(alias in requirement for alias in aliases)
    ]
    for document in documents:
        document_text = normalize(f"{document.document_type} {document.file_name}")
        if any(alias in document_text for aliases in matched_aliases for alias in aliases):
            return document

    requirement_words = [word for word in requirement.split() if len(word) >= 4]
    return next(
        (
            document
            for document in documents
            if any(word in normalize(f"{document.document_type} {document.file_name}") for word in requirement_words)
        ),
        None,
    )


def build_gap_matrix(
    requirements: list[ComplianceRequirementOut],
    tender: Tender,
    company: Company,
) -> tuple[list[GapMatrixRowOut], list[ComplianceMappingRowOut], list[PortalDocumentManifestRowOut]]:
    documents = list(company.documents)
    tender_value = parse_inr(tender.tender_value_inr)
    turnover = parse_inr(company.annual_turnover_inr)
    gap_rows: list[GapMatrixRowOut] = []
    mapping_rows: list[ComplianceMappingRowOut] = []
    manifest_rows: list[PortalDocumentManifestRowOut] = []

    for requirement in requirements:
        matched_document = find_document_match(requirement.source_text_verbatim, documents)
        if requirement.requirement_type == "financial_turnover" and tender_value and turnover:
            is_sufficient = turnover >= tender_value
            status = "matched" if is_sufficient else "weak"
            action = "Confirm turnover certificate and CA-backed financial evidence." if is_sufficient else "Revenue threshold may be deficient; obtain reviewer approval or alternate eligibility route."
            vault_file = "Company turnover metadata"
        elif requirement.requirement_type in {"technical_eligibility", "joint_venture"}:
            status = "ambiguous"
            action = "Human review required against full tender clause and technical bid narrative."
            vault_file = matched_document.file_name if matched_document else ""
        elif matched_document:
            status = "matched" if matched_document.status == "verified" else "weak"
            action = "Use verified vault document." if status == "matched" else "Review or renew vault document before upload."
            vault_file = matched_document.file_name
        else:
            status = "missing"
            action = "Compile or upload this evidence before bid submission."
            vault_file = ""

        verification_status = "verified_metadata" if status == "matched" else "needs_human_review" if status in {"weak", "ambiguous"} else "missing"
        source = "vault" if vault_file else "manual_compilation"
        upload_readiness = "ready" if status == "matched" else "needs_review" if status in {"weak", "ambiguous"} else "missing"

        gap_rows.append(
            GapMatrixRowOut(
                requirement_id=requirement.requirement_id,
                required_evidence=requirement.source_text_verbatim,
                vault_status=status,
                mapped_vault_file=vault_file,
                action_required=action,
                disqualification_risk=requirement.severity_level,
            )
        )
        mapping_rows.append(
            ComplianceMappingRowOut(
                requirement_id=requirement.requirement_id,
                tender_clause_code=requirement.page_reference,
                vault_file=vault_file,
                provenance=requirement.source_text_verbatim,
                verification_status=verification_status,
            )
        )
        manifest_rows.append(
            PortalDocumentManifestRowOut(
                requirement_id=requirement.requirement_id,
                document_name=vault_file or requirement.source_text_verbatim[:120],
                source=source,
                upload_readiness=upload_readiness,
            )
        )

    return gap_rows, mapping_rows, manifest_rows


def executive_summary(tender: Tender, company: Company, missing_count: int, weak_count: int) -> ExecutiveSummaryOut:
    match_report = build_match_report(tender, company)
    if match_report.score >= 82 and missing_count == 0:
        verdict = "Go"
    elif match_report.score >= 65 and missing_count <= 3:
        verdict = "Review"
    else:
        verdict = "No-Go"

    return ExecutiveSummaryOut(
        bid_confidence_score=match_report.score,
        go_no_go=verdict,
        rationale=(
            f"{match_report.eligibility_status}; deadline risk {match_report.deadline_risk}; "
            f"{missing_count} missing and {weak_count} weak/ambiguous compliance items."
        ),
    )


def build_portal_handoff_package(tender: Tender, company: Company) -> PortalHandoffPackageOut:
    requirements, anomalies = decompose_tender_requirements(tender)
    gap_rows, mapping_rows, manifest_rows = build_gap_matrix(requirements, tender, company)
    missing_count = sum(1 for row in gap_rows if row.vault_status == "missing")
    weak_count = sum(1 for row in gap_rows if row.vault_status in {"weak", "ambiguous"})

    detail_url = (tender.detail_url or "").lower()
    if "session" in detail_url or "directlink" in detail_url:
        anomalies.append("Tender detail URL appears session-bound; use portal search handoff if the official link expires.")
    if not tender.document_links:
        anomalies.append("Source document URLs are absent or not yet extracted; download readiness depends on official portal inspection.")

    return PortalHandoffPackageOut(
        prompt_version=PROMPT_VERSION,
        executive_summary=executive_summary(tender, company, missing_count, weak_count),
        compliance_matrix=requirements,
        bid_readiness_gap_matrix=gap_rows,
        compliance_mapping=mapping_rows,
        portal_handoff_package=PortalHandoffPackageDetailsOut(
            manifest=manifest_rows,
            prefilled_form_metadata={
                "tender_id": tender.tender_id,
                "reference_number": tender.reference_number,
                "buyer_organisation": tender.buyer_organisation,
                "submission_deadline": tender.submission_deadline,
                "company_name": company.name,
                "company_gstin": company.gstin,
                "company_pan": company.pan,
            },
            final_compliance_verification_report=(
                "Manual portal upload only. Verify every Critical item, DSC/OTP/CAPTCHA flow, file size limit, "
                "and buyer-specific upload rule before final submission."
            ),
            portal_handoff_constraints=[
                "Do not bypass CAPTCHA, DSC, OTP, login walls, or session locks.",
                "Do not auto-submit bids without explicit authorized human approval.",
                "Use this package only for preparation-to-upload parity and manual portal handoff.",
            ],
        ),
        anomalies_risks=anomalies,
    )
