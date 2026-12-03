from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from threading import Lock, RLock
from time import monotonic
from typing import Any
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.cppp import CpppAdapter
from app.core.config import get_settings
from app.core.outbound import read_limited, validate_official_source_url
from app.models import Tender
from app.services.portal_challenges import (
    PORTAL_CHALLENGE_SCAN_BYTES,
    OfficialPortalChallengeError,
    assert_no_portal_challenge,
    classify_portal_challenge,
)


CPPP_HOME = "https://eprocure.gov.in/eprocure/app"
NIC_SESSION_TTL_SECONDS = 180
NIC_SESSION_CACHE_LIMIT = 32
DOCUMENT_FILENAME_PATTERN = re.compile(r"^[^/\\<>|]{1,240}\.(?:pdf|xls|xlsx|doc|docx|zip)$", flags=re.IGNORECASE)


class DetailSearchHandoffRequired(RuntimeError):
    """Raised when a session URL expired and the tender is no longer recoverable from current public listings."""


class PortalDocumentPayloadError(RuntimeError):
    """Raised when a portal download control returns an HTML interstitial instead of the requested file."""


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


@dataclass
class NicDetailSession:
    cache_key: str
    detail_url: str
    html: str
    opener: Any
    created_at: float
    lock: Any = field(default_factory=Lock, repr=False)
    downloads: dict[str, tuple[bytes, str]] = field(default_factory=dict, repr=False)
    document_challenge: Any = field(default=None, repr=False)


@dataclass(frozen=True)
class TenderDocumentSource:
    name: str
    url: str
    container: str = ""


@dataclass
class Anchor:
    element_id: str
    href: str
    text_parts: list[str]

    @property
    def text(self) -> str:
        return clean_text("".join(self.text_parts))


_NIC_DETAIL_SESSIONS: dict[str, NicDetailSession] = {}
_NIC_DETAIL_SESSIONS_LOCK = RLock()


class DetailAnchorParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.current_anchor: Anchor | None = None
        self.anchors: list[Anchor] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a" or self.current_anchor is not None:
            return
        attrs_map = {key.lower(): value or "" for key, value in attrs}
        href = attrs_map.get("href", "")
        if not href:
            return
        self.current_anchor = Anchor(
            element_id=attrs_map.get("id", ""),
            href=urljoin(self.base_url, href),
            text_parts=[],
        )

    def handle_data(self, data: str) -> None:
        if self.current_anchor is not None:
            self.current_anchor.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.current_anchor is not None:
            self.anchors.append(self.current_anchor)
            self.current_anchor = None


class DetailTableParser(HTMLParser):
    def __init__(self, base_url: str = CPPP_HOME) -> None:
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
            self.current_cell = Cell(text_parts=[])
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


def fetch_html_with_opener(url: str, opener, context: str) -> str:
    settings = get_settings()
    validate_official_source_url(url)
    request = Request(
        url,
        headers={
            "User-Agent": "TenderAI Enterprise targeted detail extraction; no CAPTCHA bypass",
        },
    )
    with opener.open(request, timeout=settings.http_timeout_seconds) as response:
        content = read_limited(response, settings.max_source_html_mb * 1024 * 1024)
        html = content.decode("utf-8", errors="replace")
        assert_no_portal_challenge(html, context)
        return html


def fetch_html(url: str) -> str:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    return fetch_html_with_opener(url, opener, "tender-detail-html")


def fetch_binary_with_opener(url: str, opener, referer: str = "") -> tuple[bytes, str]:
    settings = get_settings()
    validate_official_source_url(url)
    headers = {
        "User-Agent": "TenderAI Enterprise document cache; no CAPTCHA bypass",
    }
    if referer:
        headers["Referer"] = referer
    request = Request(
        url,
        headers=headers,
    )
    with opener.open(request, timeout=settings.http_timeout_seconds) as response:
        content = read_limited(response, settings.max_document_download_mb * 1024 * 1024)
        assert_no_portal_challenge(content[:PORTAL_CHALLENGE_SCAN_BYTES], "tender-document-download")
        return content, response.headers.get_content_type()


def fetch_binary(url: str) -> tuple[bytes, str]:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    return fetch_binary_with_opener(url, opener)


def is_stale_session_page(html: str) -> bool:
    challenge = classify_portal_challenge(html)
    return challenge is not None and challenge.kind == "stale_session"


def is_session_bound_url(url: str) -> bool:
    value = (url or "").lower()
    return "session=" in value or "directlink" in value


def is_nic_eprocure_tender(tender: Tender) -> bool:
    value = f"{tender.source_portal} {tender.source_url} {tender.detail_url}".lower()
    return (
        "cppp" in value
        or "mahatender" in value
        or "eprocure.gov.in/eprocure/app" in value
        or "/nicgep/app" in value
    )


def normalized_match_value(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).lower()


def nic_session_cache_key(tender: Tender) -> str:
    return "|".join(
        [
            normalized_match_value(tender.source_url or CPPP_HOME),
            normalized_match_value(tender.reference_number or tender.tender_id or tender.title),
        ]
    )


def cached_nic_detail_session(tender: Tender) -> NicDetailSession | None:
    cache_key = nic_session_cache_key(tender)
    now = monotonic()
    with _NIC_DETAIL_SESSIONS_LOCK:
        expired = [
            key
            for key, session in _NIC_DETAIL_SESSIONS.items()
            if now - session.created_at > NIC_SESSION_TTL_SECONDS
        ]
        for key in expired:
            _NIC_DETAIL_SESSIONS.pop(key, None)
        return _NIC_DETAIL_SESSIONS.get(cache_key)


def store_nic_detail_session(session: NicDetailSession) -> None:
    with _NIC_DETAIL_SESSIONS_LOCK:
        if len(_NIC_DETAIL_SESSIONS) >= NIC_SESSION_CACHE_LIMIT and session.cache_key not in _NIC_DETAIL_SESSIONS:
            oldest_key = min(_NIC_DETAIL_SESSIONS, key=lambda key: _NIC_DETAIL_SESSIONS[key].created_at)
            _NIC_DETAIL_SESSIONS.pop(oldest_key, None)
        _NIC_DETAIL_SESSIONS[session.cache_key] = session


def invalidate_nic_detail_session(session: NicDetailSession) -> None:
    with _NIC_DETAIL_SESSIONS_LOCK:
        if _NIC_DETAIL_SESSIONS.get(session.cache_key) is session:
            _NIC_DETAIL_SESSIONS.pop(session.cache_key, None)


def listing_matches_tender(listing_reference: str, listing_title: str, tender: Tender) -> bool:
    tender_reference = normalized_match_value(tender.reference_number)
    listing_reference = normalized_match_value(listing_reference)
    if tender_reference and listing_reference:
        return tender_reference == listing_reference

    tender_title = normalized_match_value(tender.title)
    listing_title = normalized_match_value(listing_title)
    return bool(tender_title and listing_title and (tender_title == listing_title or tender_title in listing_title))


def fetch_fresh_nic_detail_session(tender: Tender, *, force_refresh: bool = True) -> NicDetailSession:
    if not force_refresh:
        cached = cached_nic_detail_session(tender)
        if cached is not None:
            return cached

    adapter = CpppAdapter(tender.source_url or CPPP_HOME, tender.source_portal or "NIC eProcure")
    html = adapter.fetch_listing_pages()
    listings = adapter.parse_listing(html)
    for listing in listings:
        if listing_matches_tender(listing.reference_number, listing.title, tender):
            detail_html = fetch_html_with_opener(listing.detail_url, adapter.opener, "tender-detail-html")
            session = NicDetailSession(
                cache_key=nic_session_cache_key(tender),
                detail_url=listing.detail_url,
                html=detail_html,
                opener=adapter.opener,
                created_at=monotonic(),
            )
            store_nic_detail_session(session)
            return session

    if tender.reference_number:
        search_results = adapter.search_tenders(tender.reference_number, listing_html=html)
        for listing in search_results:
            if listing_matches_tender(listing.reference_number, listing.title, tender):
                detail_html = fetch_html_with_opener(listing.detail_url, adapter.opener, "tender-detail-html")
                session = NicDetailSession(
                    cache_key=nic_session_cache_key(tender),
                    detail_url=listing.detail_url,
                    html=detail_html,
                    opener=adapter.opener,
                    created_at=monotonic(),
                )
                store_nic_detail_session(session)
                return session

    raise DetailSearchHandoffRequired(
        "Stored official detail link expired and the tender was not found by the portal's public reference search. "
        "Open the stable portal entry and search by tender reference."
    )


def fetch_fresh_nic_detail_html(tender: Tender) -> tuple[str, str]:
    session = fetch_fresh_nic_detail_session(tender, force_refresh=True)
    return session.detail_url, session.html


def parse_detail_document_sources(html: str, base_url: str = CPPP_HOME) -> list[TenderDocumentSource]:
    table_parser = DetailTableParser(base_url)
    table_parser.feed(html)
    filenames: list[str] = []
    for row in table_parser.rows:
        for cell in row:
            candidate = clean_text(cell.text)
            if DOCUMENT_FILENAME_PATTERN.fullmatch(candidate) and candidate not in filenames:
                filenames.append(candidate)

    anchor_parser = DetailAnchorParser(base_url)
    anchor_parser.feed(html)
    individual_links: dict[str, str] = {}
    packet_zip_url = ""
    for anchor in anchor_parser.anchors:
        anchor_text = clean_text(anchor.text)
        if anchor.element_id.lower().startswith("docdownoad") and DOCUMENT_FILENAME_PATTERN.fullmatch(anchor_text):
            individual_links[anchor_text.lower()] = anchor.href
        elif "download as zip file" in anchor_text.lower():
            packet_zip_url = anchor.href

    sources: list[TenderDocumentSource] = []
    for filename in filenames:
        individual_url = individual_links.get(filename.lower(), "")
        if individual_url:
            sources.append(TenderDocumentSource(name=filename, url=individual_url))
        elif packet_zip_url:
            sources.append(TenderDocumentSource(name=filename, url=packet_zip_url, container="zip"))
    return sources


def parse_detail_fields(html: str, base_url: str = CPPP_HOME) -> dict[str, str]:
    parser = DetailTableParser(base_url)
    parser.feed(html)

    fields: dict[str, str] = {}
    document_sources = parse_detail_document_sources(html, base_url)
    required_documents: list[str] = []

    for row in parser.rows:
        texts = [cell.text for cell in row]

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

    if document_sources:
        fields["document_names"] = " | ".join(source.name for source in document_sources)
        fields["document_links"] = " | ".join(source.url for source in document_sources)
    if required_documents:
        fields["required_documents"] = " | ".join(dict.fromkeys(required_documents))
    if "organisation_chain" in fields:
        buyer_organisation, buyer_department = split_organisation_chain(fields["organisation_chain"])
        fields["buyer_organisation"] = buyer_organisation
        fields["buyer_department"] = buyer_department

    return fields


def assert_downloaded_document_payload(content: bytes, media_type: str, expected_container: str = "") -> None:
    prefix = content[:512].lstrip().lower()
    if not content or media_type == "text/html" or prefix.startswith((b"<html", b"<!doctype html")):
        raise PortalDocumentPayloadError("Official portal returned an HTML interstitial instead of the document")
    if expected_container == "zip" and not zipfile.is_zipfile(io.BytesIO(content)):
        raise PortalDocumentPayloadError("Official portal packet download was not a valid ZIP archive")


def extract_document_from_zip(content: bytes, filename: str) -> bytes:
    settings = get_settings()
    max_bytes = settings.max_document_download_mb * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        member = next(
            (
                item
                for item in archive.infolist()
                if not item.is_dir() and item.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == filename.lower()
            ),
            None,
        )
        if member is None:
            raise PortalDocumentPayloadError(f"Official packet ZIP did not contain {filename}")
        if member.file_size > max_bytes:
            raise PortalDocumentPayloadError(f"{filename} exceeded the configured document size limit")
        extracted = archive.read(member)
        if len(extracted) > max_bytes:
            raise PortalDocumentPayloadError(f"{filename} exceeded the configured document size limit")
        return extracted


def fetch_nic_tender_document(tender: Tender, document_index: int) -> tuple[str, bytes, str]:
    """Fetch one NIC document using the same cookie session that produced its DirectLink."""

    if not is_nic_eprocure_tender(tender):
        raise ValueError("Tender is not backed by a supported NIC eProcure portal")

    for attempt in range(2):
        session = fetch_fresh_nic_detail_session(tender, force_refresh=attempt > 0)
        sources = parse_detail_document_sources(session.html, tender.source_url or CPPP_HOME)
        if document_index < 0 or document_index >= len(sources):
            raise IndexError("Tender document not found in refreshed official detail page")
        source = sources[document_index]

        try:
            with session.lock:
                if session.document_challenge is not None:
                    raise OfficialPortalChallengeError(session.document_challenge)
                downloaded = session.downloads.get(source.url)
                if downloaded is None:
                    downloaded = fetch_binary_with_opener(
                        source.url,
                        session.opener,
                        referer=session.detail_url,
                    )
                    assert_downloaded_document_payload(downloaded[0], downloaded[1], source.container)
                    session.downloads[source.url] = downloaded
                content, media_type = downloaded
                if source.container == "zip":
                    content = extract_document_from_zip(content, source.name)
                    media_type = "application/octet-stream"
                assert_downloaded_document_payload(content, media_type)
        except (OfficialPortalChallengeError, PortalDocumentPayloadError) as exc:
            stale_challenge = isinstance(exc, OfficialPortalChallengeError) and exc.challenge.kind == "stale_session"
            if isinstance(exc, OfficialPortalChallengeError) and exc.challenge.kind == "captcha":
                session.document_challenge = exc.challenge
            if attempt == 0 and (stale_challenge or isinstance(exc, PortalDocumentPayloadError)):
                invalidate_nic_detail_session(session)
                continue
            raise

        tender.detail_url = session.detail_url
        return source.name, content, media_type

    raise RuntimeError("Official portal returned a stale document session after refresh")


def extract_tender_detail(tender: Tender) -> dict[str, str]:
    base_url = tender.source_url or CPPP_HOME
    if is_nic_eprocure_tender(tender):
        try:
            fresh_detail_url, html = fetch_fresh_nic_detail_html(tender)
            tender.detail_url = fresh_detail_url
        except Exception:
            if is_session_bound_url(tender.detail_url):
                raise
            html = fetch_html(tender.detail_url)
    else:
        html = fetch_html(tender.detail_url)

    if is_stale_session_page(html):
        if not is_nic_eprocure_tender(tender):
            raise RuntimeError("Official portal returned a stale session page")
        fresh_detail_url, html = fetch_fresh_nic_detail_html(tender)
        tender.detail_url = fresh_detail_url
        if is_stale_session_page(html):
            raise RuntimeError("Official portal returned a stale session page after refresh")

    return parse_detail_fields(html, base_url)
