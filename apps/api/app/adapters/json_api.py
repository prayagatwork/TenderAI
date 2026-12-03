from __future__ import annotations

import json
import re
from collections import deque
from http.cookiejar import CookieJar
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.adapters.base import TenderListing, TenderSourceAdapter
from app.core.config import get_settings
from app.core.outbound import read_limited, validate_official_source_url
from app.services.portal_challenges import assert_no_portal_challenge


TITLE_KEYS = (
    "title",
    "tender_title",
    "bid_title",
    "notice_title",
    "name",
    "subject",
    "description",
    "work_description",
    "tenderName",
)
REFERENCE_KEYS = (
    "reference_number",
    "ref_no",
    "reference",
    "tender_id",
    "tender_no",
    "tender_number",
    "bid_no",
    "bid_number",
    "notice_id",
    "id",
)
CLOSING_KEYS = (
    "closing_date",
    "submission_deadline",
    "bid_end_date",
    "end_date",
    "last_date",
    "due_date",
    "closingDate",
    "bidEndDate",
)
OPENING_KEYS = (
    "bid_opening_date",
    "opening_date",
    "bid_open_date",
    "openingDate",
)
URL_KEYS = (
    "detail_url",
    "tender_url",
    "notice_url",
    "bid_url",
    "url",
    "link",
    "href",
)
COLLECTION_KEYS = ("data", "results", "items", "bids", "tenders", "records", "result", "list")


def clean_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return re.sub(r"\s+", " ", str(value)).strip()


def flatten_record(record: dict[str, Any], prefix: str = "") -> dict[str, str]:
    flattened: dict[str, str] = {}
    for key, value in record.items():
        field_name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flattened.update(flatten_record(value, field_name))
        elif isinstance(value, list):
            scalar_items = [clean_scalar(item) for item in value if not isinstance(item, (dict, list))]
            if scalar_items:
                flattened[field_name] = " | ".join(item for item in scalar_items if item)
        else:
            flattened[field_name] = clean_scalar(value)
    return flattened


def field_by_candidates(flattened: dict[str, str], candidates: tuple[str, ...]) -> str:
    normalized = {key.lower().replace("_", "").replace("-", ""): value for key, value in flattened.items()}
    for candidate in candidates:
        candidate_key = candidate.lower().replace("_", "").replace("-", "")
        if value := normalized.get(candidate_key):
            return value
    for candidate in candidates:
        candidate_key = candidate.lower().replace("_", "").replace("-", "")
        for key, value in normalized.items():
            if key.endswith(candidate_key) and value:
                return value
    return ""


def locate_record_lists(payload: Any) -> list[list[dict[str, Any]]]:
    if isinstance(payload, list):
        return [[item for item in payload if isinstance(item, dict)]]
    if not isinstance(payload, dict):
        return []

    found: list[list[dict[str, Any]]] = []
    queue: deque[Any] = deque([payload])
    visited = 0
    while queue and visited < 100:
        current = queue.popleft()
        visited += 1
        if isinstance(current, dict):
            for key, value in current.items():
                normalized_key = str(key).lower()
                if isinstance(value, list) and normalized_key in COLLECTION_KEYS:
                    records = [item for item in value if isinstance(item, dict)]
                    if records:
                        found.append(records)
                elif isinstance(value, dict) and normalized_key in COLLECTION_KEYS:
                    queue.append(value)
                elif isinstance(value, dict):
                    queue.append(value)
        elif isinstance(current, list):
            records = [item for item in current if isinstance(item, dict)]
            if records:
                found.append(records)
    return found


class PublicJsonTenderAdapter(TenderSourceAdapter):
    name = "json_api"

    def __init__(self, url: str, portal_name: str | None = None) -> None:
        self.url = url
        parsed = urlparse(url)
        self.portal_name = portal_name or parsed.hostname or "Public Tender Feed"
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch_listing_pages(self) -> str:
        settings = get_settings()
        validate_official_source_url(self.url)
        request = Request(
            self.url,
            headers={
                "Accept": "application/json,text/plain;q=0.9,*/*;q=0.8",
                "User-Agent": "TenderAI Enterprise public tender feed ingestion; no CAPTCHA bypass",
            },
        )
        with self.opener.open(request, timeout=settings.http_timeout_seconds) as response:
            content = read_limited(response, settings.max_source_html_mb * 1024 * 1024)
            assert_no_portal_challenge(content, f"{self.portal_name}-json-feed")
            return content.decode("utf-8", errors="replace")

    def parse_listing(self, html: str) -> list[TenderListing]:
        payload = json.loads(html)
        record_lists = locate_record_lists(payload)
        records = max(record_lists, key=len) if record_lists else []
        listings: list[TenderListing] = []

        for record in records:
            flattened = flatten_record(record)
            title = field_by_candidates(flattened, TITLE_KEYS)
            reference = field_by_candidates(flattened, REFERENCE_KEYS)
            if not title and not reference:
                continue

            detail_url = field_by_candidates(flattened, URL_KEYS)
            if detail_url:
                detail_url = urljoin(self.url, detail_url)

            listings.append(
                TenderListing(
                    source_portal=self.portal_name,
                    listing_type="latest_tender",
                    title=title or reference,
                    reference_number=reference,
                    closing_date=field_by_candidates(flattened, CLOSING_KEYS),
                    bid_opening_date=field_by_candidates(flattened, OPENING_KEYS),
                    detail_url=detail_url or self.url,
                    source_url=self.url,
                )
            )
        return listings
