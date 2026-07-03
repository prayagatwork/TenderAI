from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.base import TenderListing, TenderSourceAdapter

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
    def __init__(self, wanted_table_ids: list[str]):
        super().__init__(convert_charrefs=True)
        self.wanted_table_ids = set(wanted_table_ids)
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
        if tag == "table" and attrs_map.get("id", "") in self.wanted_table_ids:
            self.current_table_id = attrs_map["id"]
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
                self.current_cell.href = urljoin(CPPP_HOME, href)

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


class CpppAdapter(TenderSourceAdapter):
    name = "cppp"

    def __init__(self, url: str = CPPP_HOME) -> None:
        self.url = url
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch_listing_pages(self) -> str:
        request = Request(
            self.url,
            headers={
                "User-Agent": "TenderAI Enterprise public HTML extraction; no CAPTCHA bypass",
            },
        )
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")

    def parse_listing(self, html: str) -> list[TenderListing]:
        parser = TenderTableParser(["activeTenders", "activeCorrigendums"])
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
                        source_portal="CPPP eProcure",
                        listing_type=listing_type,
                        title=serial_match.group(1) if serial_match else title,
                        reference_number=row[1].text,
                        closing_date=row[2].text,
                        bid_opening_date=row[3].text,
                        detail_url=row[0].href,
                        source_url=self.url,
                    )
                )
        return records
