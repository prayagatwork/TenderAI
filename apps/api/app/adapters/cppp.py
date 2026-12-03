from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.base import TenderListing, TenderSourceAdapter
from app.core.config import get_settings
from app.core.outbound import read_limited, validate_official_source_url
from app.services.portal_challenges import assert_no_portal_challenge

CPPP_HOME = "https://eprocure.gov.in/eprocure/app"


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


class TenderTableParser(HTMLParser):
    def __init__(self, wanted_table_ids: list[str] | None = None, base_url: str = CPPP_HOME):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.wanted_table_ids = set(wanted_table_ids or [])
        self.current_table_id = ""
        self.in_wanted_table = False
        self.in_row = False
        self.in_cell = False
        self.current_row: list[Cell] = []
        self.current_cell: Cell | None = None
        self.rows_by_table: dict[str, list[list[Cell]]] = {table_id: [] for table_id in self.wanted_table_ids}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag == "table" and (not self.wanted_table_ids or attrs_map.get("id", "") in self.wanted_table_ids):
            self.current_table_id = attrs_map.get("id") or f"table_{len(self.rows_by_table) + 1}"
            self.rows_by_table.setdefault(self.current_table_id, [])
            self.in_wanted_table = True
        if not self.in_wanted_table:
            return
        if tag == "tr":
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
        if self.in_wanted_table and self.in_cell and self.current_cell is not None:
            self.current_cell.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if not self.in_wanted_table:
            return
        if tag in {"td", "th"} and self.in_cell:
            if self.current_cell is not None:
                self.current_row.append(self.current_cell)
            self.current_cell = None
            self.in_cell = False
        elif tag == "tr" and self.in_row:
            if any(cell.text for cell in self.current_row):
                self.rows_by_table[self.current_table_id].append(self.current_row)
            self.current_row = []
            self.in_row = False
        elif tag == "table":
            self.current_table_id = ""
            self.in_wanted_table = False


class TenderSearchFormParser(HTMLParser):
    """Capture the public quick-search form, including Tapestry's session fields."""

    def __init__(self, form_id: str = "tenderSearch") -> None:
        super().__init__(convert_charrefs=True)
        self.form_id = form_id
        self.in_form = False
        self.action = ""
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag == "form":
            self.in_form = attrs_map.get("id") == self.form_id
            if self.in_form:
                self.action = attrs_map.get("action", "")
            return
        if tag != "input" or not self.in_form:
            return
        name = attrs_map.get("name", "")
        input_type = attrs_map.get("type", "text").lower()
        if not name or input_type in {"button", "file", "image", "reset"}:
            return
        self.fields[name] = attrs_map.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form" and self.in_form:
            self.in_form = False


class CpppAdapter(TenderSourceAdapter):
    name = "cppp"

    def __init__(self, url: str = CPPP_HOME, portal_name: str = "CPPP eProcure") -> None:
        self.url = url
        self.portal_name = portal_name
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch_listing_pages(self) -> str:
        settings = get_settings()
        validate_official_source_url(self.url)
        request = Request(
            self.url,
            headers={
                "User-Agent": "TenderAI Enterprise public HTML extraction; no CAPTCHA bypass",
            },
        )
        with self.opener.open(request, timeout=settings.http_timeout_seconds) as response:
            content = read_limited(response, settings.max_source_html_mb * 1024 * 1024)
            html = content.decode("utf-8", errors="replace")
            assert_no_portal_challenge(html, f"{self.portal_name}-listing-html")
            return html

    def search_tenders(self, search_term: str, listing_html: str | None = None) -> list[TenderListing]:
        """Use the portal's public reference/ID/title search in the current cookie session."""

        search_term = clean_text(search_term)
        if len(search_term) < 3:
            return []

        html = listing_html if listing_html is not None else self.fetch_listing_pages()
        form = TenderSearchFormParser()
        form.feed(html)
        if not form.action or "SearchDescription" not in form.fields:
            return []

        form.fields["SearchDescription"] = search_term
        search_url = urljoin(self.url, form.action)
        validate_official_source_url(search_url)
        request = Request(
            search_url,
            data=urlencode(form.fields).encode("utf-8"),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": self.url,
                "User-Agent": "TenderAI Enterprise public tender reference search; no CAPTCHA bypass",
            },
        )
        settings = get_settings()
        with self.opener.open(request, timeout=settings.http_timeout_seconds) as response:
            content = read_limited(response, settings.max_source_html_mb * 1024 * 1024)
            search_html = content.decode("utf-8", errors="replace")
            assert_no_portal_challenge(search_html, f"{self.portal_name}-reference-search-html")
        return self.parse_search_results(search_html)

    def parse_listing(self, html: str) -> list[TenderListing]:
        parser = TenderTableParser(["activeTenders", "activeCorrigendums"], self.url)
        parser.feed(html)
        records: list[TenderListing] = []
        for table_id, listing_type in [("activeTenders", "latest_tender"), ("activeCorrigendums", "latest_corrigendum")]:
            for row in parser.rows_by_table.get(table_id, []):
                if len(row) < 4:
                    continue
                title = row[0].text
                serial_match = re.match(r"^\d+\.\s*(.*)$", title)
                records.append(
                    TenderListing(
                        source_portal=self.portal_name,
                        listing_type=listing_type,
                        title=serial_match.group(1) if serial_match else title,
                        reference_number=row[1].text,
                        closing_date=row[2].text,
                        bid_opening_date=row[3].text,
                        detail_url=row[0].href,
                        source_url=self.url,
                    )
                )
        if not records:
            records = self.parse_listing_from_structural_tables(html)
        return records

    def parse_listing_from_structural_tables(self, html: str) -> list[TenderListing]:
        parser = TenderTableParser(base_url=self.url)
        parser.feed(html)
        records: list[TenderListing] = []
        for rows in parser.rows_by_table.values():
            for row in rows:
                if len(row) < 4:
                    continue
                row_text = " ".join(cell.text.lower() for cell in row)
                if not any(marker in row_text for marker in ["tender", "bid", "closing", "opening"]):
                    continue
                link_cell = next((cell for cell in row if cell.href), row[0])
                serial_match = re.match(r"^\d+\.\s*(.*)$", link_cell.text)
                title = serial_match.group(1) if serial_match else link_cell.text
                if not title or not link_cell.href:
                    continue
                records.append(
                    TenderListing(
                        source_portal=self.portal_name,
                        listing_type="latest_tender",
                        title=title,
                        reference_number=row[1].text if len(row) > 1 else "",
                        closing_date=row[2].text if len(row) > 2 else "",
                        bid_opening_date=row[3].text if len(row) > 3 else "",
                        detail_url=link_cell.href,
                        source_url=self.url,
                    )
                )
        return records

    def parse_search_results(self, html: str) -> list[TenderListing]:
        parser = TenderTableParser(base_url=self.url)
        parser.feed(html)
        records: list[TenderListing] = []
        seen_urls: set[str] = set()
        for rows in parser.rows_by_table.values():
            for row in rows:
                if len(row) < 5:
                    continue
                link_cell = next((cell for cell in row if cell.href and "service=direct" in cell.href), None)
                if link_cell is None or link_cell.href in seen_urls:
                    continue
                bracketed_values = [clean_text(value) for value in re.findall(r"\[([^\]]+)\]", link_cell.text)]
                title = bracketed_values[0] if bracketed_values else link_cell.text
                reference_number = bracketed_values[1] if len(bracketed_values) > 1 else ""
                if not title:
                    continue
                records.append(
                    TenderListing(
                        source_portal=self.portal_name,
                        listing_type="search_result",
                        title=title,
                        reference_number=reference_number,
                        closing_date=row[2].text,
                        bid_opening_date=row[3].text,
                        detail_url=link_cell.href,
                        source_url=self.url,
                    )
                )
                seen_urls.add(link_cell.href)
        return records
