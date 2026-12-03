from __future__ import annotations

import hashlib
from dataclasses import dataclass
from mimetypes import guess_type
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Tender, TenderDocument
from app.services.detail_extraction import (
    PortalDocumentPayloadError,
    assert_downloaded_document_payload,
    extract_document_from_zip,
    fetch_binary,
    fetch_nic_tender_document,
    is_nic_eprocure_tender,
)
from app.services.portal_challenges import OfficialPortalChallengeError


PLACEHOLDER_DOCUMENT_NAMES = {".pdf", ".xls", ".xlsx", ".doc", ".docx", ".zip"}
MAX_CACHED_DOCUMENTS_PER_TENDER = 30


@dataclass(frozen=True)
class TenderDocumentCacheSummary:
    requested: int
    cached: int
    already_cached: int
    failed: int
    manual_upload_required: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class TenderDocumentImportItem:
    file_name: str
    status: str
    message: str


@dataclass(frozen=True)
class TenderDocumentImportSummary:
    cached_document_names: tuple[str, ...]
    items: tuple[TenderDocumentImportItem, ...]


def split_pipe(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split("|") if part.strip()]


def tender_document_cache_root(tender_id: int) -> Path:
    return get_settings().resolved_upload_dir / "tenders" / str(tender_id)


def tender_document_cache_path(tender_id: int, filename: str) -> Path:
    suffix = Path(filename).suffix.lower()
    if suffix not in PLACEHOLDER_DOCUMENT_NAMES:
        suffix = ""
    digest = hashlib.sha256(filename.strip().encode("utf-8")).hexdigest()[:24]
    return tender_document_cache_root(tender_id) / f"{digest}{suffix}"


def cached_tender_document_is_valid(tender: Tender, filename: str) -> bool:
    path = tender_document_cache_path(tender.id, filename)
    if not path.exists() or not path.is_file():
        return False
    max_bytes = get_settings().max_document_download_mb * 1024 * 1024
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        return False
    with path.open("rb") as handle:
        prefix = handle.read(512)
    try:
        assert_downloaded_document_payload(prefix, guess_type(filename)[0] or "application/octet-stream")
    except PortalDocumentPayloadError:
        return False
    return True


def read_cached_tender_document(tender: Tender, filename: str) -> tuple[bytes, str] | None:
    path = tender_document_cache_path(tender.id, filename)
    if not cached_tender_document_is_valid(tender, filename):
        return None
    return path.read_bytes(), guess_type(filename)[0] or "application/octet-stream"


def write_cached_tender_document(tender: Tender, filename: str, content: bytes) -> Path:
    root = tender_document_cache_root(tender.id)
    root.mkdir(parents=True, exist_ok=True)
    path = tender_document_cache_path(tender.id, filename)
    temporary = root / f".{path.name}.{uuid4().hex}.tmp"
    temporary.write_bytes(content)
    temporary.replace(path)
    return path


def sync_tender_document_records(tender: Tender, db: Session) -> list[TenderDocument]:
    names = split_pipe(tender.document_names)
    links = split_pipe(tender.document_links)
    existing_by_name = {document.name: document for document in tender.documents}
    records: list[TenderDocument] = []

    for index, name in enumerate(names[:MAX_CACHED_DOCUMENTS_PER_TENDER]):
        url = links[index] if index < len(links) else ""
        document = existing_by_name.get(name)
        if document is None:
            document = TenderDocument(tender_id=tender.id, name=name)
            db.add(document)
        document.url = url
        document.file_type = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if cached_tender_document_is_valid(tender, name):
            document.extraction_status = "cached"
        elif document.extraction_status == "cached":
            document.extraction_status = "indexed"
        elif not document.extraction_status:
            document.extraction_status = "indexed"
        records.append(document)

    for document in list(tender.documents):
        if document.name.strip().lower() in PLACEHOLDER_DOCUMENT_NAMES:
            db.delete(document)

    return records


def cache_tender_document_pack(tender: Tender, db: Session) -> TenderDocumentCacheSummary:
    names = split_pipe(tender.document_names)[:MAX_CACHED_DOCUMENTS_PER_TENDER]
    links = split_pipe(tender.document_links)
    records = sync_tender_document_records(tender, db)
    cached = 0
    already_cached = 0
    errors: list[str] = []
    manual_upload_required = 0

    for index, name in enumerate(names):
        document = records[index]
        if cached_tender_document_is_valid(tender, name):
            document.extraction_status = "cached"
            already_cached += 1
            continue
        try:
            if is_nic_eprocure_tender(tender):
                resolved_name, content, _media_type = fetch_nic_tender_document(tender, index)
            else:
                if index >= len(links):
                    raise RuntimeError("No downloadable source URL is available")
                resolved_name = name
                content, _media_type = fetch_binary(links[index])
            if resolved_name != name:
                raise RuntimeError(f"Official portal returned unexpected document: {resolved_name}")
            write_cached_tender_document(tender, name, content)
            document.extraction_status = "cached"
            cached += 1
        except Exception as exc:
            needs_manual_upload = isinstance(exc, OfficialPortalChallengeError) and exc.challenge.kind == "captcha"
            document.extraction_status = "manual_upload_required" if needs_manual_upload else "cache_failed"
            if needs_manual_upload:
                manual_upload_required += 1
            errors.append(f"{name}: {exc}"[:500])

    return TenderDocumentCacheSummary(
        requested=len(names),
        cached=cached,
        already_cached=already_cached,
        failed=len(errors),
        manual_upload_required=manual_upload_required,
        errors=tuple(errors),
    )


def cache_single_tender_document(
    tender: Tender,
    document_index: int,
    db: Session,
) -> tuple[str, bytes, str]:
    names = split_pipe(tender.document_names)
    links = split_pipe(tender.document_links)
    if document_index < 0 or document_index >= len(names):
        raise IndexError("Tender document not found")

    name = names[document_index]
    cached = read_cached_tender_document(tender, name)
    if cached is not None:
        content, media_type = cached
        return name, content, media_type

    if is_nic_eprocure_tender(tender):
        resolved_name, content, media_type = fetch_nic_tender_document(tender, document_index)
    else:
        if document_index >= len(links):
            raise RuntimeError("No downloadable source URL is available")
        resolved_name = name
        content, media_type = fetch_binary(links[document_index])
    if resolved_name != name:
        raise RuntimeError(f"Official portal returned unexpected document: {resolved_name}")

    write_cached_tender_document(tender, name, content)
    records = sync_tender_document_records(tender, db)
    if document_index < len(records):
        records[document_index].extraction_status = "cached"
    return name, content, media_type


def import_tender_document_payloads(
    tender: Tender,
    payloads: list[tuple[str, bytes, str]],
    db: Session,
) -> TenderDocumentImportSummary:
    expected_names = split_pipe(tender.document_names)[:MAX_CACHED_DOCUMENTS_PER_TENDER]
    expected_by_lower = {name.lower(): name for name in expected_names}
    records = sync_tender_document_records(tender, db)
    records_by_name = {record.name: record for record in records}
    cached_names: list[str] = []
    items: list[TenderDocumentImportItem] = []

    def store_expected(name: str, content: bytes, media_type: str) -> None:
        assert_downloaded_document_payload(content, media_type)
        write_cached_tender_document(tender, name, content)
        record = records_by_name.get(name)
        if record is not None:
            record.extraction_status = "cached"
        if name not in cached_names:
            cached_names.append(name)

    for uploaded_name, content, media_type in payloads:
        base_name = Path(uploaded_name or "official_document").name
        if base_name.lower().endswith(".zip"):
            try:
                assert_downloaded_document_payload(content, media_type, expected_container="zip")
            except PortalDocumentPayloadError as exc:
                items.append(TenderDocumentImportItem(base_name, "rejected", str(exc)))
                continue

            archive_matches: list[str] = []
            for expected_name in expected_names:
                try:
                    extracted = extract_document_from_zip(content, expected_name)
                except PortalDocumentPayloadError:
                    continue
                store_expected(expected_name, extracted, guess_type(expected_name)[0] or "application/octet-stream")
                archive_matches.append(expected_name)
            if archive_matches:
                items.append(
                    TenderDocumentImportItem(
                        base_name,
                        "cached",
                        f"Imported {len(archive_matches)} matching tender documents from ZIP.",
                    )
                )
            else:
                items.append(
                    TenderDocumentImportItem(base_name, "rejected", "ZIP did not contain any expected tender filenames.")
                )
            continue

        expected_name = expected_by_lower.get(base_name.lower())
        if expected_name is None:
            items.append(
                TenderDocumentImportItem(
                    base_name,
                    "rejected",
                    "Filename does not match a document listed on the official tender page.",
                )
            )
            continue
        try:
            store_expected(expected_name, content, media_type)
        except PortalDocumentPayloadError as exc:
            items.append(TenderDocumentImportItem(base_name, "rejected", str(exc)))
            continue
        items.append(TenderDocumentImportItem(base_name, "cached", "Stored in TenderAI document cache."))

    return TenderDocumentImportSummary(cached_document_names=tuple(cached_names), items=tuple(items))
