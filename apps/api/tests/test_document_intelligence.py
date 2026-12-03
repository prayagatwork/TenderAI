from __future__ import annotations

import io
import stat
import zipfile

import pytest
from pypdf import PdfWriter

from app.services.document_intelligence import (
    DocumentLimitExceeded,
    IntelligenceLimits,
    UnsafeArchiveError,
    extract_document_intelligence,
    parse_inr_thresholds,
    parse_period_constraints,
)


def _zip_bytes(files: dict[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compression) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


def _docx_bytes() -> bytes:
    document_xml = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t>The bidder must have average annual turnover of not less than INR 2.5 crore during the last three financial years.</w:t></w:r></w:p>
        <w:p><w:r><w:t>Page one</w:t><w:br w:type="page"/><w:t>GST registration is mandatory.</w:t></w:r></w:p>
        <w:tbl>
          <w:tr><w:tc><w:p><w:r><w:t>Requirement</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Value</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>EMD</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Rs. 1,20,000</w:t></w:r></w:p></w:tc></w:tr>
        </w:tbl>
      </w:body>
    </w:document>"""
    return _zip_bytes(
        {
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": document_xml,
        }
    )


def _xlsx_bytes() -> bytes:
    workbook = b"""<?xml version="1.0"?>
    <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
      xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
      <sheets><sheet name="Eligibility" sheetId="1" r:id="rId1"/></sheets>
    </workbook>"""
    relationships = b"""<?xml version="1.0"?>
    <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>
    </Relationships>"""
    shared_strings = b"""<?xml version="1.0"?>
    <sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
      <si><t>Requirement</t></si><si><t>Condition</t></si><si><t>Similar work</t></si>
      <si><t>Completed similar works of at least Rs. 50 lakh within the last 7 years</t></si>
    </sst>"""
    worksheet = b"""<?xml version="1.0"?>
    <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
      <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
      <row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" t="s"><v>3</v></c></row>
    </sheetData></worksheet>"""
    return _zip_bytes(
        {
            "[Content_Types].xml": b"<Types/>",
            "xl/workbook.xml": workbook,
            "xl/_rels/workbook.xml.rels": relationships,
            "xl/sharedStrings.xml": shared_strings,
            "xl/worksheets/sheet1.xml": worksheet,
        }
    )


def _blank_pdf(pages: int = 2) -> bytes:
    output = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.write(output)
    return output.getvalue()


def test_exact_inr_and_period_parsing_uses_comparators_and_decimal_math():
    text = (
        "Minimum turnover shall be not less than INR 2.50 crore during the last three financial years; "
        "EMD amount of Rs. 1,20,000/-; bank solvency above 5.25 lakh."
    )

    thresholds = parse_inr_thresholds(text)
    periods = parse_period_constraints(text)

    assert [(item.amount_inr, item.comparator) for item in thresholds] == [
        (25_000_000, "gte"),
        (120_000, "eq"),
        (525_000, "gt"),
    ]
    assert periods[0].count == 3
    assert periods[0].unit == "financial_year"


def test_inr_parser_supports_written_indian_amounts_and_fiscal_years():
    thresholds = parse_inr_thresholds("Rupees Two Crore Fifty Lakh only")
    periods = parse_period_constraints("FY 2021-22, FY 2022-23 and FY 2023-24")

    assert thresholds[0].amount_inr == 25_000_000
    assert periods[0].fiscal_years == ((2021, 2022), (2022, 2023), (2023, 2024))


def test_fiscal_year_range_expands_intervening_years():
    periods = parse_period_constraints("Eligible turnover from FY 2021-22 to FY 2023-24")

    assert periods[0].fiscal_years == ((2021, 2022), (2022, 2023), (2023, 2024))


def test_numeric_and_written_duplicate_amount_is_returned_once():
    thresholds = parse_inr_thresholds("EMD amount of Rs. 5,000/- (Rupees Five Thousand only)")

    assert [(item.amount_inr, item.comparator) for item in thresholds] == [(5_000, "eq")]


@pytest.mark.parametrize(
    ("text", "comparator"),
    [
        ("Minimum annual turnover of INR 1 crore", "gte"),
        ("Turnover shall not exceed INR 1 crore", "lte"),
        ("Turnover not below INR 1 crore", "gte"),
    ],
)
def test_financial_comparator_phrasing(text: str, comparator: str):
    assert parse_inr_thresholds(text)[0].comparator == comparator


def test_fiscal_year_parser_accepts_typographic_dash():
    periods = parse_period_constraints("Financial years FY 2021\u201322 to FY 2023\u201324")

    assert periods[0].fiscal_years == ((2021, 2022), (2022, 2023), (2023, 2024))


def test_csv_extracts_table_clause_exact_threshold_and_row_citation():
    content = (
        "Requirement,Condition\n"
        'Turnover,"Bidder must have average annual turnover not less than INR 2.5 crore during the last three financial years"\n'
    ).encode()

    result = extract_document_intelligence("eligibility.csv", content)

    assert result.artifacts[0].detected_format == "csv"
    assert result.tables[0].headers == ("Requirement", "Condition")
    clause = next(item for item in result.clauses if item.requirement_type == "financial_turnover")
    assert clause.thresholds[0].amount_inr == 25_000_000
    assert clause.thresholds[0].comparator == "gte"
    assert clause.periods[0].count == 3
    assert clause.citation.row_start == 2
    assert clause.citation.reference == "eligibility.csv#table=1&row=2"


def test_html_extracts_paragraphs_and_tables_with_structural_citations():
    content = b"""
    <html><head><style>.hidden {display:none}</style><script>bad()</script></head><body>
      <p>GST registration is mandatory.</p>
      <table><tr><th>Requirement</th><th>Amount</th></tr>
      <tr><td>EMD</td><td>Rs. 50,000</td></tr></table>
    </body></html>
    """

    result = extract_document_intelligence("notice.html", content)

    assert len(result.tables) == 1
    assert all("bad()" not in block.text for block in result.blocks)
    gst = next(item for item in result.clauses if item.canonical_document == "gst")
    emd = next(item for item in result.clauses if item.requirement_type == "emd")
    assert gst.citation.paragraph_index == 1
    assert emd.thresholds[0].amount_inr == 50_000
    assert emd.citation.table_index == 1
    assert emd.citation.row_start == 2


def test_docx_extracts_paragraphs_manual_pages_and_tables():
    result = extract_document_intelligence("NIT.docx", _docx_bytes())

    assert result.artifacts[0].detected_format == "docx"
    assert result.tables[0].headers == ("Requirement", "Value")
    turnover = next(item for item in result.clauses if item.requirement_type == "financial_turnover")
    gst = next(item for item in result.clauses if item.canonical_document == "gst")
    emd = next(item for item in result.clauses if item.requirement_type == "emd")
    assert turnover.citation.page_number == 1
    assert turnover.citation.approximate_page is True
    assert gst.citation.page_number == 2
    assert emd.thresholds[0].amount_inr == 120_000
    assert emd.citation.table_index == 1


def test_xlsx_extracts_sheet_rows_and_structured_clause():
    result = extract_document_intelligence("criteria.xlsx", _xlsx_bytes())

    assert result.tables[0].title == "Eligibility"
    clause = next(item for item in result.clauses if item.requirement_type == "technical_eligibility")
    assert clause.thresholds[0].amount_inr == 5_000_000
    assert clause.thresholds[0].comparator == "gte"
    assert clause.periods[0].count == 7
    assert clause.citation.sheet_name == "Eligibility"
    assert clause.citation.row_start == 2


def test_pdf_uses_page_scoped_ocr_fallback_and_preserves_exact_page_citation():
    calls: list[int] = []

    def fake_ocr(_content: bytes, page_number: int) -> str:
        calls.append(page_number)
        if page_number == 2:
            return "The bidder must submit EMD of INR 75,000."
        return "Scanned cover page"

    result = extract_document_intelligence("scan.pdf", _blank_pdf(), ocr_engine=fake_ocr)

    assert calls == [1, 2]
    assert result.artifacts[0].ocr_used is True
    emd = next(item for item in result.clauses if item.requirement_type == "emd")
    assert emd.thresholds[0].amount_inr == 75_000
    assert emd.citation.page_number == 2
    assert emd.citation.reference == "scan.pdf#page=2"
    assert emd.requires_human_review is True


def test_safe_zip_recurses_into_supported_documents_without_writing_members():
    bundle = _zip_bytes(
        {
            "forms/criteria.csv": b"Requirement,Condition\nGST,GST registration is mandatory\n",
            "readme.bin": b"unsupported",
        },
        compression=zipfile.ZIP_STORED,
    )

    result = extract_document_intelligence("bundle.zip", bundle)

    assert result.artifacts[0].source_document == "bundle.zip!/forms/criteria.csv"
    assert any(clause.canonical_document == "gst" for clause in result.clauses)
    assert any("Skipped unsupported archive member" in warning for warning in result.warnings)


def test_zip_rejects_path_traversal_before_reading_members():
    malicious = _zip_bytes({"../escape.csv": b"a,b\n1,2\n"}, compression=zipfile.ZIP_STORED)

    with pytest.raises(UnsafeArchiveError, match="Unsafe ZIP member path"):
        extract_document_intelligence("malicious.zip", malicious)


def test_zip_enforces_declared_member_size_limit():
    bundle = _zip_bytes({"large.csv": b"A" * 128}, compression=zipfile.ZIP_STORED)
    limits = IntelligenceLimits(max_member_bytes=64)

    with pytest.raises(DocumentLimitExceeded, match="exceeds 64 bytes"):
        extract_document_intelligence("large.zip", bundle, limits=limits)


def test_zip_rejects_symbolic_link_members():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        link = zipfile.ZipInfo("linked.csv")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, "target.csv")

    with pytest.raises(UnsafeArchiveError, match="Symbolic links"):
        extract_document_intelligence("links.zip", output.getvalue())


def test_zip_rejects_case_ambiguous_duplicate_members():
    bundle = _zip_bytes(
        {"Tender.csv": b"a,b\n1,2\n", "tender.CSV": b"a,b\n3,4\n"},
        compression=zipfile.ZIP_STORED,
    )

    with pytest.raises(UnsafeArchiveError, match="Duplicate ZIP member name"):
        extract_document_intelligence("duplicates.zip", bundle)


def test_zip_enforces_total_entry_limit():
    bundle = _zip_bytes(
        {"one.csv": b"a,b\n1,2\n", "two.csv": b"a,b\n3,4\n"},
        compression=zipfile.ZIP_STORED,
    )

    with pytest.raises(DocumentLimitExceeded, match="exceed 1 entries"):
        extract_document_intelligence(
            "entries.zip",
            bundle,
            limits=IntelligenceLimits(max_archive_entries=1),
        )


def test_document_mime_extension_mismatch_is_reported_from_detected_bytes():
    result = extract_document_intelligence(
        "wrong.pdf",
        b"<html><body><p>PAN card is mandatory.</p></body></html>",
        "application/pdf",
    )

    assert result.artifacts[0].detected_format == "html"
    assert any("did not match detected format" in warning for warning in result.warnings)
