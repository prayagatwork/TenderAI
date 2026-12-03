from app.models import Company, CompanyDocument, Tender
from app.services.matching import (
    analyze_match,
    build_match_report,
    deadline_risk,
    detect_document_class,
    extract_tender_requirements,
)


def test_build_match_report_marks_threshold_evidence_review_required():
    tender = Tender(
        id=10,
        source_portal="CPPP eProcure",
        source_url="https://eprocure.gov.in/eprocure/app",
        detail_url="https://eprocure.gov.in/eprocure/app",
        tender_id="TENDER-10",
        reference_number="REF-10",
        title="Civil maintenance tender",
        product_category="Civil Works",
        work_description="Civil maintenance and repair works",
        tender_value_inr="10000000",
        submission_deadline="31-Dec-2099",
        required_documents="GST | PAN | EPFO | Experience Certificate",
        document_names="",
    )
    company = Company(
        id=20,
        tenant_id=1,
        name="Ready Bidder",
        industry="Civil",
        annual_turnover_inr="20000000",
        years_experience=6,
        capabilities="civil maintenance",
    )
    company.documents = [
        CompanyDocument(company_id=20, document_type="GST Registration", file_name="gst.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=20, document_type="PAN Card", file_name="pan.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=20, document_type="EPFO Registration", file_name="epfo.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=20, document_type="Experience Certificate", file_name="experience.pdf", status="verified", confidence=0.95),
    ]

    report = build_match_report(tender, company)
    analysis = analyze_match(tender, company)

    assert report.eligibility_status == "review_required"
    assert report.score >= 75
    assert report.missing_documents == ""
    assert "experience" in report.weak_documents
    assert analysis.score_breakdown["document_coverage"] > 0
    assert any(item.required == "experience" and item.status == "weak" for item in analysis.evidence_matrix)
    assert analysis.automation_summary["total_requirements"] >= 4
    assert analysis.automation_summary["automation_confidence"] > 0
    assert analysis.bid_pack_manifest
    assert any(item.owner == "Technical Bid" for item in analysis.bid_plan)
    assert not any(item.requirement_type == "financial_turnover" for item in analysis.requirement_matrix)


def test_tender_value_is_not_treated_as_turnover_eligibility():
    tender = Tender(
        id=14,
        source_portal="Partner feed",
        source_url="https://example.com/tender/14",
        detail_url="https://example.com/tender/14",
        tender_id="TENDER-14",
        reference_number="REF-14",
        title="High-value supply tender",
        work_description="Supply of equipment",
        tender_value_inr="INR 20 crore",
        required_documents="GST | PAN",
        submission_deadline="31-Dec-2099",
    )
    company = Company(
        id=23,
        tenant_id=1,
        name="Qualified Small Bidder",
        industry="Equipment",
        annual_turnover_inr="INR 2.5 crore",
        years_experience=5,
        capabilities="equipment supply",
    )
    company.documents = [
        CompanyDocument(company_id=23, document_type="GST Registration", file_name="gst.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=23, document_type="PAN Card", file_name="pan.pdf", status="verified", confidence=0.95),
    ]

    analysis = analyze_match(tender, company)

    assert not any(item.requirement_type == "financial_turnover" for item in analysis.requirement_matrix)
    assert not any("turnover is below tender value" in flag.lower() for flag in analysis.red_flags)
    assert analysis.score_breakdown["financial_fit"] == 12


def test_deadline_risk_classifies_closed_date():
    assert deadline_risk("01-Jan-2020") == "closed"


def test_short_document_aliases_do_not_match_inside_words():
    assert detect_document_class("Building design drawings") == ""
    assert detect_document_class("ESIC registration certificate") == "esic"


def test_requirement_extraction_filters_source_document_noise():
    tender = Tender(
        id=12,
        source_portal="CPPP eProcure",
        source_url="https://eprocure.gov.in/eprocure/app",
        detail_url="https://eprocure.gov.in/eprocure/app",
        tender_id="TENDER-12",
        reference_number="REF-12",
        title="Maintenance tender",
        work_description="Maintenance service tender",
        required_documents=(
            "NIT for maintenance | Provide scanned copy of EMD | Designed, Developed and Hosted by National Informatics Centre | "
            "Performance report of works | Document Download / Sale Start Date | Independent External Monitor/Remarks | "
            "ii) Scanned copy of proof of depositing E-Tender processing fee to CRB/DDA. | ix) Scanned copy of Cancel Cheque."
        ),
        document_names="Tendernotice_1.pdf | .pdf | BOQ_123.xls | Tender Document | AS PER NIT",
    )

    requirements = extract_tender_requirements(tender)
    labels = [item.label for item in requirements]
    source_text = " | ".join(item.source_text for item in requirements).lower()

    assert "EMD / bid security proof" in labels
    assert "Similar work experience evidence" in labels
    assert "BOQ / price bid" in labels
    assert "Bank details / cancelled cheque" in labels
    assert "national informatics centre" not in source_text
    assert "document download" not in source_text
    assert "independent external monitor" not in source_text
    assert "tendernotice_1.pdf" not in source_text
    assert ".pdf" not in source_text


def test_match_analysis_flags_missing_critical_bid_evidence():
    tender = Tender(
        id=11,
        source_portal="CPPP eProcure",
        source_url="https://eprocure.gov.in/eprocure/app",
        detail_url="https://eprocure.gov.in/eprocure/app",
        tender_id="TENDER-11",
        reference_number="REF-11",
        title="Security manpower tender",
        product_category="Manpower",
        work_description="Deployment of trained security manpower with EPFO and ESIC compliance",
        tender_value_inr="50000000",
        emd_amount_inr="100000",
        submission_deadline="31-Dec-2099",
        required_documents="GST | PAN | EPFO | ESIC | Labour License | Experience Certificate | Turnover Certificate | EMD",
        document_names="",
    )
    company = Company(
        id=21,
        tenant_id=1,
        name="Partial Bidder",
        industry="Security",
        annual_turnover_inr="12000000",
        years_experience=2,
        capabilities="security manpower",
    )
    company.documents = [
        CompanyDocument(company_id=21, document_type="GST Registration", file_name="gst.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=21, document_type="PAN Card", file_name="pan.pdf", status="verified", confidence=0.95),
    ]

    analysis = analyze_match(tender, company)

    assert analysis.automation_summary["critical_blockers"] >= 1
    assert analysis.automation_summary["recommended_next_step"] == "Resolve critical missing evidence before commercial pricing."
    assert any(item.priority == "P0" and item.status == "blocked" for item in analysis.bid_plan)
    assert any("turnover" in flag.lower() for flag in analysis.red_flags)
    assert any(item.readiness == "missing" for item in analysis.bid_pack_manifest)


def test_extracted_turnover_threshold_drives_critical_financial_blocker():
    tender = Tender(
        id=13,
        source_portal="CPPP eProcure",
        source_url="https://eprocure.gov.in/eprocure/app",
        detail_url="https://eprocure.gov.in/eprocure/app",
        tender_id="TENDER-13",
        reference_number="REF-13",
        title="Facility management tender",
        product_category="Facility Management",
        work_description="Facility management services",
        submission_deadline="31-Dec-2099",
        required_documents="Turnover threshold >= INR 20000000 [NIT.pdf#page=14] | Similar work threshold >= INR 5000000 [NIT.pdf#page=15]",
        document_names="",
    )
    company = Company(
        id=22,
        tenant_id=1,
        name="Low Turnover Bidder",
        industry="Facility Management",
        annual_turnover_inr="12000000",
        years_experience=5,
        capabilities="facility management",
    )
    company.documents = [
        CompanyDocument(company_id=22, document_type="Turnover Certificate", file_name="turnover.pdf", status="verified", confidence=0.95),
        CompanyDocument(company_id=22, document_type="Experience Certificate", file_name="experience.pdf", status="verified", confidence=0.95),
    ]

    analysis = analyze_match(tender, company)
    turnover = next(item for item in analysis.requirement_matrix if item.requirement_type == "financial_turnover")

    assert turnover.threshold_inr == 20_000_000
    assert turnover.disqualification_risk == "critical_blocker"
    assert any("below extracted turnover threshold" in flag for flag in analysis.red_flags)
