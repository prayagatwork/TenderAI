from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.base import TenderListing, TenderSourceAdapter
from app.core.config import get_settings
from app.core.outbound import read_limited, validate_official_source_url
from app.services.portal_challenges import assert_no_portal_challenge


def clean_text(value: str) -> str:
    value = unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


class Cell:
    def __init__(self) -> None:
        self.text_parts: list[str] = []
        self.href = ""

    @property
    def text(self) -> str:
        return clean_text("".join(self.text_parts))


class StructuralTableParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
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
                self.current_cell.href = urljoin(self.base_url, href)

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


class GenericTenderListingAdapter(TenderSourceAdapter):
    name = "generic_table"

    def __init__(self, url: str, portal_name: str | None = None) -> None:
        self.url = url
        parsed = urlparse(url)
        self.portal_name = portal_name or parsed.hostname or "Generic Tender Portal"
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch_listing_pages(self) -> str:
        settings = get_settings()
        validate_official_source_url(self.url)
        request = Request(
            self.url,
            headers={
                "User-Agent": "TenderAI Enterprise public tender listing extraction; no CAPTCHA bypass",
            },
        )
        with self.opener.open(request, timeout=settings.http_timeout_seconds) as response:
            content = read_limited(response, settings.max_source_html_mb * 1024 * 1024)
            html = content.decode("utf-8", errors="replace")
            assert_no_portal_challenge(html, f"{self.portal_name}-listing-html")
            return html

    def parse_listing(self, html: str) -> list[TenderListing]:
        parser = StructuralTableParser(self.url)
        parser.feed(html)
        records: list[TenderListing] = []
        for row in parser.rows:
            if len(row) < 2:
                continue
            link_cell = next((cell for cell in row if cell.href), row[0])
            row_text = " ".join(cell.text.lower() for cell in row)
            if not link_cell.href or not any(marker in row_text for marker in ["tender", "bid", "rfp", "nit", "closing"]):
                continue
            title = re.sub(r"^\d+\.\s*", "", link_cell.text)
            reference = next((cell.text for cell in row[1:] if re.search(r"[A-Za-z0-9]/|[A-Za-z]{2,}[-/]\d+", cell.text)), "")
            closing_date = next((cell.text for cell in row[1:] if re.search(r"\d{1,2}[-/][A-Za-z0-9]{2,}[-/]\d{2,4}", cell.text)), "")
            records.append(
                TenderListing(
                    source_portal=self.portal_name,
                    listing_type="latest_tender",
                    title=title or link_cell.text,
                    reference_number=reference,
                    closing_date=closing_date,
                    bid_opening_date="",
                    detail_url=link_cell.href,
                    source_url=self.url,
                )
            )
        return records
