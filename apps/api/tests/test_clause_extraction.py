from app.services.clause_extraction import (
    DocumentPageText,
    clauses_to_required_documents,
    extract_clauses_from_pages,
    parse_inr_amount,
)


def test_parse_inr_amount_handles_crore_lakh_and_plain_rupees():
    assert parse_inr_amount("Average annual turnover of Rs. 2 crore") == 20_000_000
    assert parse_inr_amount("EMD amount INR 5.5 lakh") == 550_000
    assert parse_inr_amount("Tender fee Rs. 25000") == 25_000


def test_extract_clauses_from_tender_text_with_provenance_and_thresholds():
    pages = [
        DocumentPageText(
            source_document="NIT.pdf",
            page_number=14,
            extraction_method="unit_test",
            text="""
            The bidder should have average annual turnover of Rs. 2 crore during the last three financial years.
            The bidder must have completed similar works of value not less than INR 50 lakh within last 7 years.
            Earnest Money Deposit (EMD) of Rs. 1,20,000 shall be submitted with the technical bid.
            GST registration, PAN card, EPFO and ESIC registration certificates are mandatory.
            Joint venture or consortium is not allowed for this tender.
            All documents must be digitally signed using DSC and uploaded in PDF format.
            """,
        )
    ]

    clauses = extract_clauses_from_pages(pages)
    labels = [clause.label for clause in clauses]
    by_type = {clause.requirement_type: clause for clause in clauses}

    assert "Turnover threshold" in labels
    assert "Similar work threshold" in labels
    assert "EMD / bid security" in labels
    assert "GST registration" in labels
    assert "EPFO registration" in labels
    assert "ESIC registration" in labels
    assert "JV / consortium clause" in labels
    assert "Signing / upload rule" in labels
    assert by_type["financial_turnover"].threshold_inr == 20_000_000
    assert by_type["financial_turnover"].period == "last three financial years"
    assert all(clause.page_reference == "NIT.pdf#page=14" for clause in clauses)
    assert all(clause.confidence >= 70 for clause in clauses)


def test_clauses_to_required_documents_preserves_page_reference():
    clauses = extract_clauses_from_pages(
        [
            DocumentPageText(
                source_document="eligibility.pdf",
                page_number=3,
                extraction_method="unit_test",
                text="The bidder shall submit EMD of Rs. 50000 and GST registration certificate.",
            )
        ]
    )

    required_documents = clauses_to_required_documents(clauses)

    assert "EMD / bid security" in required_documents
    assert "GST registration" in required_documents
    assert "eligibility.pdf#page=3" in required_documents
