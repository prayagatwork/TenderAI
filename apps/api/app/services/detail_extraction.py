from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.cppp import CpppAdapter
from app.models import Tender


CPPP_HOME = "https://eprocure.gov.in/eprocure/app"


def clean_text(value: str) -> str:
    value = unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


@dataclass
class Cell:
    text_parts: list[str]
    href: str = ""

    @property
    def text(self) -> str:
        return clean_text("".join(self.text_parts))


class DetailTableParser(HTMLParser):
    def __init__(self) -> None:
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
            self.current_cell = Cell(text_parts=[])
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


FIELD_ALIASES = {
    "bid_submission_end_date": "submission_deadline",
    "tender_value_in_inr": "tender_value_inr",
    "emd_amount_in_inr": "emd_amount_inr",
    "tender_fee_in_inr": "tender_fee_inr",
    "period_of_work_days": "period_of_work_days",
}

DETAIL_TO_TENDER_FIELDS = {
    "tender_id",
    "tender_reference_number",
    "tender_type",
    "tender_category",
    "product_category",
    "work_description",
    "location",
    "pincode",
    "tender_value_inr",
    "emd_amount_inr",
    "tender_fee_inr",
    "published_date",
    "submission_deadline",
    "bid_opening_date",
    "period_of_work_days",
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


def fetch_html(url: str) -> str:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    request = Request(
        url,
        headers={
            "User-Agent": "TenderAI Enterprise targeted detail extraction; no CAPTCHA bypass",
        },
    )
    with opener.open(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def fetch_binary(url: str) -> tuple[bytes, str]:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    request = Request(
        url,
        headers={
            "User-Agent": "TenderAI Enterprise document cache; no CAPTCHA bypass",
        },
    )
    with opener.open(request, timeout=45) as response:
        return response.read(), response.headers.get_content_type()


def is_stale_session_page(html: str) -> bool:
    lowered = html.lower()
    return "your session has timed out" in lowered or "stale session" in lowered


def refresh_cppp_detail_url(tender: Tender) -> str:
    adapter = CpppAdapter(tender.source_url or CPPP_HOME)
    html = adapter.fetch_listing_pages()
    listings = adapter.parse_listing(html)
    for listing in listings:
        if listing.reference_number == tender.reference_number or listing.title == tender.title:
            return listing.detail_url
    return tender.detail_url


def parse_detail_fields(html: str) -> dict[str, str]:
    parser = DetailTableParser()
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

        for index in range(0, len(texts) - 1, 2):
            label = FIELD_ALIASES.get(normalize_label(texts[index]), normalize_label(texts[index]))
            value = clean_text(texts[index + 1]).replace("\xa0", " ")
            if not label or not value:
                continue
            if label in {"sno", "document_name", "description", "document_size_in_kb"}:
                continue
            if label in DETAIL_TO_TENDER_FIELDS or label == "organisation_chain":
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

    return fields


def extract_tender_detail(tender: Tender) -> dict[str, str]:
    try:
        html = fetch_html(tender.detail_url)
    except Exception:
        if "CPPP" not in tender.source_portal.upper():
            raise
        fresh_detail_url = refresh_cppp_detail_url(tender)
        html = fetch_html(fresh_detail_url)
        tender.detail_url = fresh_detail_url

    if is_stale_session_page(html):
        if "CPPP" not in tender.source_portal.upper():
            raise RuntimeError("Official portal returned a stale session page")
        fresh_detail_url = refresh_cppp_detail_url(tender)
        html = fetch_html(fresh_detail_url)
        tender.detail_url = fresh_detail_url
        if is_stale_session_page(html):
            raise RuntimeError("Official portal returned a stale session page after refresh")

    return parse_detail_fields(html)
