#!/usr/bin/env python3
"""
Prototype scraper for public tender listings.

This intentionally does not bypass CAPTCHA or login flows. It extracts only
tables that are rendered in publicly accessible HTML.
"""

from __future__ import annotations

import csv
import re
import sys
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener


CPPP_HOME = "https://eprocure.gov.in/eprocure/app"
OUTPUT_CSV = Path.home() / "Desktop" / "cppp_latest_tenders.csv"
ENRICHED_OUTPUT_CSV = Path.home() / "Desktop" / "cppp_enriched_latest_tenders.csv"


def clean_text(value: str) -> str:
    value = unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


@dataclass
class Cell:
    text_parts: list[str] = field(default_factory=list)
    href: str = ""

    @property
    def text(self) -> str:
        return clean_text("".join(self.text_parts))


class TenderTableParser(HTMLParser):
    """Extract rows from CPPP homepage tables by table id."""

    def __init__(self, wanted_table_ids: Iterable[str]):
        super().__init__(convert_charrefs=True)
        self.wanted_table_ids = set(wanted_table_ids)
        self.current_table_id = ""
        self.in_wanted_table = False
        self.in_row = False
        self.in_cell = False
        self.current_row: list[Cell] = []
        self.current_cell: Cell | None = None
        self.rows_by_table: dict[str, list[list[Cell]]] = {
            table_id: [] for table_id in self.wanted_table_ids
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): value or "" for key, value in attrs}

        if tag.lower() == "table":
            table_id = attrs_map.get("id", "")
            if table_id in self.wanted_table_ids:
                self.current_table_id = table_id
                self.in_wanted_table = True

        if not self.in_wanted_table:
            return

        if tag.lower() == "tr":
            self.in_row = True
            self.current_row = []
        elif tag.lower() in {"td", "th"} and self.in_row:
            self.in_cell = True
            self.current_cell = Cell()
        elif tag.lower() == "a" and self.in_cell and self.current_cell is not None:
            href = attrs_map.get("href", "")
            if href:
                self.current_cell.href = urljoin(CPPP_HOME, href)

    def handle_data(self, data: str) -> None:
        if self.in_wanted_table and self.in_cell and self.current_cell is not None:
            self.current_cell.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self.in_wanted_table:
            return

        if tag.lower() in {"td", "th"} and self.in_cell:
            if self.current_cell is not None:
                self.current_row.append(self.current_cell)
            self.current_cell = None
            self.in_cell = False
        elif tag.lower() == "tr" and self.in_row:
            if any(cell.text for cell in self.current_row):
                self.rows_by_table[self.current_table_id].append(self.current_row)
            self.current_row = []
            self.in_row = False
        elif tag.lower() == "table":
            self.current_table_id = ""
            self.in_wanted_table = False
            self.in_row = False
            self.in_cell = False


class TableParser(HTMLParser):
    """Collect all visible table rows/cells from a detail page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_table = False
        self.in_row = False
        self.in_cell = False
        self.current_row: list[Cell] = []
        self.current_cell: Cell | None = None
        self.rows: list[list[Cell]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag == "table":
            self.in_table = True
        elif tag == "tr" and self.in_table:
            self.in_row = True
            self.current_row = []
        elif tag in {"td", "th"} and self.in_row:
            self.in_cell = True
            self.current_cell = Cell()
        elif tag == "a" and self.in_cell and self.current_cell is not None:
            href = attrs_map.get("href", "")
            if href:
                self.current_cell.href = urljoin(CPPP_HOME, href)

    def handle_data(self, data: str) -> None:
        if self.in_cell and self.current_cell is not None:
            self.current_cell.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self.in_cell:
            if self.current_cell is not None:
                self.current_row.append(self.current_cell)
            self.current_cell = None
            self.in_cell = False
        elif tag == "tr" and self.in_row:
            if any(cell.text for cell in self.current_row):
                self.rows.append(self.current_row)
            self.current_row = []
            self.in_row = False
        elif tag == "table":
            self.in_table = False


def make_opener():
    return build_opener(HTTPCookieProcessor(CookieJar()))


def fetch_html(opener, url: str) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 tender-intelligence-prototype "
                "(public HTML extraction; no CAPTCHA bypass)"
            )
        },
    )
    with opener.open(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def extract_cppp_latest(opener) -> list[dict[str, str]]:
    html = fetch_html(opener, CPPP_HOME)
    parser = TenderTableParser(["activeTenders", "activeCorrigendums"])
    parser.feed(html)

    records: list[dict[str, str]] = []

    for table_id, listing_type in [
        ("activeTenders", "latest_tender"),
        ("activeCorrigendums", "latest_corrigendum"),
    ]:
        for row in parser.rows_by_table.get(table_id, []):
            # CPPP homepage rows are: title, reference number, closing date,
            # bid opening date. Skip malformed rows conservatively.
            if len(row) < 4:
                continue

            title = row[0].text
            serial_match = re.match(r"^\d+\.\s*(.*)$", title)
            title = serial_match.group(1) if serial_match else title

            records.append(
                {
                    "source_portal": "CPPP eProcure",
                    "listing_type": listing_type,
                    "title": title,
                    "reference_number": row[1].text,
                    "closing_date": row[2].text,
                    "bid_opening_date": row[3].text,
                    "detail_url": row[0].href,
                    "source_url": CPPP_HOME,
                }
            )

    return records


def normalize_label(value: str) -> str:
    value = clean_text(value).replace("₹", "INR")
    value = value.replace("(Days)", "_days")
    value = value.replace("/", " ")
    value = value.replace(".", "")
    value = re.sub(r"\s+", "_", value)
    value = re.sub(r"[^A-Za-z0-9_]", "", value)
    return re.sub(r"_+", "_", value).strip("_").lower()


def split_organisation_chain(value: str) -> tuple[str, str]:
    parts = [part.strip() for part in value.split("||") if part.strip()]
    return (parts[0] if parts else "", parts[-1] if len(parts) > 1 else "")


FIELD_ALIASES = {
    "tender_value_in_inr": "tender_value_inr",
    "emd_amount_in_inr": "emd_amount_inr",
    "tender_fee_in_inr": "tender_fee_inr",
    "nda_pre_qualification": "nda_pre_qualification",
    "period_of_work_days": "period_of_work_days",
    "bid_validity_days": "bid_validity_days",
}

ALLOWED_DETAIL_LABELS = {
    "organisation_chain",
    "tender_reference_number",
    "tender_id",
    "withdrawal_allowed",
    "tender_type",
    "form_of_contract",
    "tender_category",
    "no_of_covers",
    "general_technical_evaluation_allowed",
    "itemwise_technical_evaluation_allowed",
    "payment_mode",
    "is_multi_currency_allowed_for_boq",
    "is_multi_currency_allowed_for_fee",
    "allow_two_stage_bidding",
    "tender_fee_inr",
    "fee_payable_to",
    "fee_payable_at",
    "tender_fee_exemption_allowed",
    "emd_amount_inr",
    "emd_exemption_allowed",
    "emd_fee_type",
    "emd_percentage",
    "emd_payable_to",
    "emd_payable_at",
    "title",
    "work_description",
    "nda_pre_qualification",
    "independent_external_monitor_remarks",
    "tender_value_inr",
    "product_category",
    "sub_category",
    "contract_type",
    "bid_validity_days",
    "period_of_work_days",
    "location",
    "pincode",
    "pre_bid_meeting_place",
    "pre_bid_meeting_address",
    "pre_bid_meeting_date",
    "bid_opening_place",
    "should_allow_nda_tender",
    "allow_preferential_bidder",
    "published_date",
    "bid_opening_date",
    "document_download_sale_start_date",
    "document_download_sale_end_date",
    "clarification_start_date",
    "clarification_end_date",
    "bid_submission_start_date",
    "bid_submission_end_date",
    "name",
    "address",
}

REQUIRED_DOCUMENT_KEYWORDS = {
    "affidavit",
    "boq",
    "certificate",
    "challan",
    "copy",
    "document",
    "earnest",
    "emd",
    "enlistment",
    "epf",
    "epfo",
    "esi",
    "esic",
    "experience",
    "gst",
    "license",
    "nit",
    "pan",
    "power_of_attorney",
    "proof",
    "registration",
    "solvency",
    "tender_acceptance",
    "turnover",
    "undertaking",
}


def parse_detail_fields(html: str) -> dict[str, str]:
    parser = TableParser()
    parser.feed(html)

    fields: dict[str, str] = {}
    document_names: list[str] = []
    document_links: list[str] = []
    required_documents: list[str] = []

    for row in parser.rows:
        texts = [cell.text for cell in row]

        for cell in row:
            lower_text = cell.text.lower()
            if any(ext in lower_text for ext in [".pdf", ".xls", ".xlsx", ".doc", ".docx", ".zip"]):
                document_names.append(cell.text)
                if cell.href:
                    document_links.append(cell.href)

        # CPPP rows are usually label/value pairs: label, value, label, value.
        for index in range(0, len(texts) - 1, 2):
            label = normalize_label(texts[index])
            label = FIELD_ALIASES.get(label, label)
            value = clean_text(texts[index + 1]).replace("\xa0", " ")
            if not label or not value:
                continue
            if label in {"sno", "document_name", "description", "document_size_in_kb"}:
                continue
            if label in ALLOWED_DETAIL_LABELS:
                fields.setdefault(label, value)
            elif any(keyword in label for keyword in REQUIRED_DOCUMENT_KEYWORDS):
                candidate = clean_text(texts[index])
                if candidate and candidate.lower() not in {"pdf", "xls", ".pdf", ".xls"}:
                    required_documents.append(candidate)

    if document_names:
        fields["document_names"] = " | ".join(dict.fromkeys(document_names))
    if document_links:
        fields["document_links"] = " | ".join(dict.fromkeys(document_links))
    if required_documents:
        fields["required_documents"] = " | ".join(dict.fromkeys(required_documents))

    if "organisation_chain" in fields:
        buyer_organisation, buyer_department = split_organisation_chain(fields["organisation_chain"])
        fields["buyer_organisation"] = buyer_organisation
        fields["buyer_department"] = buyer_department

    # Avoid ambiguous generic names in downstream matching.
    if "name" in fields:
        fields["tender_inviting_authority_name"] = fields["name"]
    if "address" in fields:
        fields["tender_inviting_authority_address"] = fields["address"]

    return fields


def build_enriched_records(opener, records: list[dict[str, str]]) -> list[dict[str, str]]:
    enriched: list[dict[str, str]] = []
    for record in records:
        if record["listing_type"] != "latest_tender":
            continue

        try:
            detail_html = fetch_html(opener, record["detail_url"])
            detail_fields = parse_detail_fields(detail_html)
        except Exception as exc:
            detail_fields = {"detail_fetch_error": str(exc)}

        row = {**record, **detail_fields}
        if row.get("tender_reference_number"):
            row["reference_number"] = row["tender_reference_number"]
        if row.get("bid_submission_end_date"):
            row["closing_date"] = row["bid_submission_end_date"]
        enriched.append(row)

    return enriched


def write_csv(records: list[dict[str, str]], path: Path) -> None:
    fieldnames = [
        "source_portal",
        "listing_type",
        "title",
        "reference_number",
        "closing_date",
        "bid_opening_date",
        "detail_url",
        "source_url",
    ]
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def write_enriched_csv(records: list[dict[str, str]], path: Path) -> None:
    preferred_fieldnames = [
        "source_portal",
        "listing_type",
        "title",
        "tender_id",
        "reference_number",
        "organisation_chain",
        "buyer_organisation",
        "buyer_department",
        "tender_type",
        "form_of_contract",
        "tender_category",
        "product_category",
        "sub_category",
        "contract_type",
        "work_description",
        "tender_value_inr",
        "emd_amount_inr",
        "emd_exemption_allowed",
        "emd_fee_type",
        "tender_fee_inr",
        "tender_fee_exemption_allowed",
        "fee_payable_to",
        "fee_payable_at",
        "location",
        "pincode",
        "period_of_work_days",
        "bid_validity_days",
        "published_date",
        "document_download_sale_start_date",
        "document_download_sale_end_date",
        "bid_submission_start_date",
        "bid_submission_end_date",
        "closing_date",
        "bid_opening_date",
        "bid_opening_place",
        "pre_bid_meeting_place",
        "pre_bid_meeting_address",
        "pre_bid_meeting_date",
        "nda_pre_qualification",
        "tender_inviting_authority_name",
        "tender_inviting_authority_address",
        "required_documents",
        "document_names",
        "document_links",
        "detail_url",
        "source_url",
        "detail_fetch_error",
    ]
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=preferred_fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)


def main() -> int:
    opener = make_opener()
    records = extract_cppp_latest(opener)
    write_csv(records, OUTPUT_CSV)
    enriched_records = build_enriched_records(opener, records)
    write_enriched_csv(enriched_records, ENRICHED_OUTPUT_CSV)
    print(f"Wrote {len(records)} public listing records to {OUTPUT_CSV}")
    print(f"Wrote {len(enriched_records)} enriched active tender records to {ENRICHED_OUTPUT_CSV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
