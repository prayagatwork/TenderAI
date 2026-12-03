from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import yaml
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.adapters.base import TenderListing
from app.adapters.factory import create_adapter
from app.core.config import get_settings
from app.core.outbound import validate_official_source_url
from app.models import ScraperRun, Tender, TenderSource
from app.services.audit import audit
from app.services.portal_challenges import OfficialPortalChallengeError


@dataclass(frozen=True)
class SourceConfig:
    name: str
    adapter: str
    url: str
    source_type: str = "html"
    acquisition_mode: str = "public_html"
    access_policy: str = "public_only_fail_closed"
    document_strategy: str = "detail_page_links"
    frequency: str = "daily"
    enabled: bool = True
    operator_action: str = ""
    notes: str = ""
    policy: dict[str, Any] | None = None


@dataclass(frozen=True)
class SourceRunResult:
    source_name: str
    adapter: str
    url: str
    status: str
    acquisition_mode: str = "public_html"
    document_strategy: str = "detail_page_links"
    source_health: str = "unknown"
    records_found: int = 0
    records_inserted: int = 0
    duplicates: int = 0
    sample: list[TenderListing] | None = None
    error_message: str = ""
    operator_action: str = ""


PUBLIC_ACQUISITION_MODES = {"public_html", "public_json"}

DEFAULT_OPERATOR_ACTIONS = {
    "disabled_source": "Source is registered but disabled. Enable only after adapter validation or official feed approval.",
    "manual_required": "Use operator import, email alert ingestion, or an authorized partner feed for this source.",
    "no_records": "Public endpoint was reachable, but no parseable tender rows were found. Check the URL/adapter mapping or use operator import.",
    "failed": "Review adapter mapping, allowlist, and source policy before retrying.",
    "success": "Source is reachable through public acquisition. Schedule low-frequency ingestion and monitor document coverage.",
}


def source_run_status_to_health(status: str) -> str:
    if status == "success":
        return "reachable"
    if status.startswith("blocked_"):
        return status
    if status in {"manual_required", "disabled_source", "no_records"}:
        return status
    return "failed"


def load_source_configs(path: Path | None = None) -> list[SourceConfig]:
    registry_path = path or get_settings().resolved_source_registry_path
    if not registry_path.exists():
        return []
    payload = yaml.safe_load(registry_path.read_text(encoding="utf-8")) or {}
    configs = []
    for raw_source in payload.get("sources", []):
        if not raw_source.get("name") or not raw_source.get("url") or not raw_source.get("adapter"):
            continue
        configs.append(
            SourceConfig(
                name=str(raw_source["name"]),
                adapter=str(raw_source["adapter"]),
                url=str(raw_source["url"]),
                source_type=str(raw_source.get("type") or "html"),
                acquisition_mode=str(raw_source.get("acquisition_mode") or raw_source.get("mode") or "public_html"),
                access_policy=str(raw_source.get("access_policy") or "public_only_fail_closed"),
                document_strategy=str(raw_source.get("document_strategy") or "detail_page_links"),
                frequency=str(raw_source.get("frequency") or "daily"),
                enabled=bool(raw_source.get("enabled", True)),
                operator_action=str(raw_source.get("operator_action") or ""),
                notes=str(raw_source.get("notes") or ""),
                policy=dict(raw_source.get("policy") or {}),
            )
        )
    return configs


def sync_source_registry(db: Session, configs: list[SourceConfig] | None = None) -> list[TenderSource]:
    sources = []
    for config in configs or load_source_configs():
        source = db.scalar(select(TenderSource).where(TenderSource.name == config.name))
        if source is None:
            source = TenderSource(name=config.name, adapter=config.adapter, url=config.url)
            db.add(source)
            db.flush()
        source.name = config.name
        source.adapter = config.adapter
        source.source_type = config.source_type
        source.acquisition_mode = config.acquisition_mode
        source.access_policy = config.access_policy
        source.document_strategy = config.document_strategy
        source.url = config.url
        source.frequency = config.frequency
        source.enabled = config.enabled
        if config.operator_action:
            source.operator_action = config.operator_action
        if config.notes:
            source.notes = config.notes
        sources.append(source)
    for source in sources:
        db.execute(
            update(Tender)
            .where(
                Tender.source_portal == source.name,
                or_(Tender.source_id.is_(None), Tender.source_id != source.id),
            )
            .values(source_id=source.id)
        )
    return sources


def config_from_source(source: TenderSource) -> SourceConfig:
    return SourceConfig(
        name=source.name,
        adapter=source.adapter,
        url=source.url,
        source_type=source.source_type,
        acquisition_mode=source.acquisition_mode,
        access_policy=source.access_policy,
        document_strategy=source.document_strategy,
        frequency=source.frequency,
        enabled=source.enabled,
        operator_action=source.operator_action,
        notes=source.notes,
    )


def generated_tender_external_id(source_name: str, listing: TenderListing) -> str:
    source_slug = re.sub(r"[^a-z0-9]+", "-", source_name.lower()).strip("-") or "source"
    label = listing.reference_number or listing.title or listing.detail_url or source_slug
    label_slug = re.sub(r"[^a-zA-Z0-9]+", "-", label).strip("-")[:72] or "tender"
    stable_parts = "|".join([source_name, listing.reference_number, listing.detail_url or listing.title])
    digest = hashlib.sha256(stable_parts.encode("utf-8")).hexdigest()[:16]
    return f"{source_slug}-{label_slug}-{digest}"[:120]


def listing_exists(db: Session, source_name: str, listing: TenderListing) -> bool:
    external_id = generated_tender_external_id(source_name, listing)
    if db.scalar(select(Tender.id).where(Tender.tender_id == external_id)):
        return True
    if listing.reference_number and db.scalar(
        select(Tender.id).where(
            Tender.source_portal == (listing.source_portal or source_name),
            Tender.reference_number == listing.reference_number,
        )
    ):
        return True
    if listing.detail_url and db.scalar(
        select(Tender.id).where(
            Tender.source_portal == (listing.source_portal or source_name),
            Tender.detail_url == listing.detail_url,
        )
    ):
        return True
    return False


def existing_tender_count(db: Session, source_name: str, listings: list[TenderListing]) -> int:
    duplicate_count = 0
    for listing in listings:
        if listing_exists(db, source_name, listing):
            duplicate_count += 1
    return duplicate_count


def fetch_source_listings(config: SourceConfig, max_records: int = 100) -> list[TenderListing]:
    if config.acquisition_mode not in PUBLIC_ACQUISITION_MODES:
        raise ValueError(f"Source requires non-public acquisition path: {config.acquisition_mode}")
    validate_official_source_url(config.url)
    adapter = create_adapter(config.adapter, config.url, config.name)
    html = adapter.fetch_listing_pages()
    return adapter.parse_listing(html)[:max_records]


def listing_extraction_confidence(listing: TenderListing) -> float:
    fields = [
        listing.title,
        listing.reference_number,
        listing.closing_date,
        listing.bid_opening_date,
        listing.detail_url,
        listing.source_url,
    ]
    present = sum(1 for value in fields if str(value or "").strip())
    return round(0.35 + (present / len(fields) * 0.35), 2)


def insert_listing(db: Session, source: TenderSource, listing: TenderListing) -> bool:
    external_id = generated_tender_external_id(source.name, listing)
    if listing_exists(db, source.name, listing):
        return False

    db.add(
        Tender(
            source_id=source.id,
            source_portal=listing.source_portal or source.name,
            source_url=listing.source_url or source.url,
            detail_url=listing.detail_url,
            listing_type=listing.listing_type or "latest_tender",
            tender_id=external_id,
            reference_number=listing.reference_number or external_id,
            title=listing.title,
            submission_deadline=listing.closing_date,
            bid_opening_date=listing.bid_opening_date,
            extraction_confidence=listing_extraction_confidence(listing),
        )
    )
    db.flush()
    return True


def normalize_import_listing(source: TenderSource, listing: TenderListing) -> TenderListing:
    source_url = urljoin(source.url, listing.source_url or source.url)
    detail_url = urljoin(source.url, listing.detail_url or source_url)
    validate_official_source_url(source_url)
    validate_official_source_url(detail_url)

    title = listing.title.strip()
    if not title:
        raise ValueError("Imported tender rows must include a title")

    return TenderListing(
        source_portal=listing.source_portal or source.name,
        listing_type=listing.listing_type or "latest_tender",
        title=title,
        reference_number=listing.reference_number.strip(),
        closing_date=listing.closing_date.strip(),
        bid_opening_date=listing.bid_opening_date.strip(),
        detail_url=detail_url,
        source_url=source_url,
    )


def get_or_create_import_source(db: Session, source_name: str, source_url: str) -> TenderSource:
    validate_official_source_url(source_url)
    source = db.scalar(select(TenderSource).where(TenderSource.name == source_name))
    if source is not None:
        source.acquisition_mode = "operator_import"
        source.access_policy = "operator_verified_source_links"
        source.document_strategy = "operator_uploaded_documents"
        source.health_status = "manual_required"
        if not source.operator_action:
            source.operator_action = "Validate source links and import rows from a human-reviewed CSV, mailbox, or partner feed."
        return source

    source = TenderSource(
        name=source_name,
        adapter="manual_import",
        source_type="import",
        acquisition_mode="operator_import",
        access_policy="operator_verified_source_links",
        document_strategy="operator_uploaded_documents",
        url=source_url,
        frequency="manual",
        enabled=False,
        health_status="manual_required",
        operator_action="Validate source links and import rows from a human-reviewed CSV, mailbox, or partner feed.",
    )
    db.add(source)
    db.flush()
    return source


def import_tender_listings(
    db: Session,
    source_name: str,
    source_url: str,
    listings: list[TenderListing],
) -> SourceRunResult:
    source = get_or_create_import_source(db, source_name, source_url)
    normalized = [normalize_import_listing(source, listing) for listing in listings]
    run = ScraperRun(source_id=source.id, status="running", started_at=datetime.now(UTC))
    db.add(run)
    db.flush()

    inserted = 0
    for listing in normalized:
        if insert_listing(db, source, listing):
            inserted += 1

    run.status = "success"
    run.records_found = len(normalized)
    run.records_inserted = inserted
    run.finished_at = datetime.now(UTC)
    duplicates = len(normalized) - inserted
    source.health_status = "reachable"
    source.last_checked_at = datetime.now(UTC)
    source.last_success_at = source.last_checked_at
    source.last_records_found = len(normalized)
    source.last_error = ""
    audit(
        db,
        "source_import.completed",
        "tender_source",
        source.id,
        {"source": source.name, "received": len(normalized), "inserted": inserted, "duplicates": duplicates},
    )
    return SourceRunResult(
        source_name=source.name,
        adapter=source.adapter,
        url=source.url,
        acquisition_mode=source.acquisition_mode,
        document_strategy=source.document_strategy,
        source_health="reachable",
        status="success",
        records_found=len(normalized),
        records_inserted=inserted,
        duplicates=duplicates,
        sample=normalized[:5],
        operator_action=source.operator_action,
    )


def preview_source(config: SourceConfig, db: Session | None = None, max_records: int = 100) -> SourceRunResult:
    if not config.enabled:
        return SourceRunResult(
            source_name=config.name,
            adapter=config.adapter,
            url=config.url,
            acquisition_mode=config.acquisition_mode,
            document_strategy=config.document_strategy,
            source_health="disabled_source",
            status="disabled_source",
            error_message="Source is disabled in the registry.",
            operator_action=config.operator_action or DEFAULT_OPERATOR_ACTIONS["disabled_source"],
        )

    if config.acquisition_mode not in PUBLIC_ACQUISITION_MODES:
        return SourceRunResult(
            source_name=config.name,
            adapter=config.adapter,
            url=config.url,
            acquisition_mode=config.acquisition_mode,
            document_strategy=config.document_strategy,
            source_health="manual_required",
            status="manual_required",
            error_message=f"Configured acquisition mode is {config.acquisition_mode}; network probe skipped.",
            operator_action=config.operator_action or DEFAULT_OPERATOR_ACTIONS["manual_required"],
        )

    try:
        listings = fetch_source_listings(config, max_records)
        duplicates = existing_tender_count(db, config.name, listings) if db is not None else 0
        if not listings:
            return SourceRunResult(
                source_name=config.name,
                adapter=config.adapter,
                url=config.url,
                acquisition_mode=config.acquisition_mode,
                document_strategy=config.document_strategy,
                source_health="no_records",
                status="no_records",
                records_found=0,
                duplicates=duplicates,
                sample=[],
                error_message="Public source was reachable, but no parseable tender rows were found.",
                operator_action=config.operator_action or DEFAULT_OPERATOR_ACTIONS["no_records"],
            )
        return SourceRunResult(
            source_name=config.name,
            adapter=config.adapter,
            url=config.url,
            acquisition_mode=config.acquisition_mode,
            document_strategy=config.document_strategy,
            source_health="reachable",
            status="success",
            records_found=len(listings),
            duplicates=duplicates,
            sample=listings[:5],
            operator_action=config.operator_action or DEFAULT_OPERATOR_ACTIONS["success"],
        )
    except OfficialPortalChallengeError as exc:
        status = f"blocked_{exc.challenge.kind}"
        return SourceRunResult(
            source_name=config.name,
            adapter=config.adapter,
            url=config.url,
            acquisition_mode=config.acquisition_mode,
            document_strategy=config.document_strategy,
            source_health=status,
            status=status,
            error_message=str(exc),
            operator_action=exc.challenge.operator_action,
        )
    except Exception as exc:
        return SourceRunResult(
            source_name=config.name,
            adapter=config.adapter,
            url=config.url,
            acquisition_mode=config.acquisition_mode,
            document_strategy=config.document_strategy,
            source_health="failed",
            status="failed",
            error_message=str(exc),
            operator_action=config.operator_action or DEFAULT_OPERATOR_ACTIONS["failed"],
        )


def update_source_health_from_result(source: TenderSource, result: SourceRunResult) -> None:
    now = datetime.now(UTC)
    source.health_status = result.source_health or source_run_status_to_health(result.status)
    source.last_checked_at = now
    source.last_records_found = result.records_found
    source.last_error = result.error_message
    source.operator_action = result.operator_action or source.operator_action
    if result.status == "success":
        source.last_success_at = now


def probe_source(db: Session, source: TenderSource, max_records: int = 50) -> SourceRunResult:
    result = preview_source(config_from_source(source), db=db, max_records=max_records)
    update_source_health_from_result(source, result)
    audit(
        db,
        "source_probe.completed",
        "tender_source",
        source.id,
        {"source": source.name, "status": result.status, "records_found": result.records_found},
    )
    return result


def ingest_source(db: Session, source: TenderSource, max_records: int = 100) -> SourceRunResult:
    config = config_from_source(source)
    if not source.enabled or source.acquisition_mode not in PUBLIC_ACQUISITION_MODES:
        result = preview_source(config, db=db, max_records=max_records)
        update_source_health_from_result(source, result)
        return result

    run = ScraperRun(source_id=source.id, status="running", started_at=datetime.now(UTC))
    db.add(run)
    db.flush()

    try:
        listings = fetch_source_listings(config, max_records)
    except OfficialPortalChallengeError as exc:
        run.status = "failed"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        audit(db, "scraper_run.failed", "scraper_run", run.id, {"source": source.name, "status": exc.challenge.kind})
        result = SourceRunResult(
            source_name=source.name,
            adapter=source.adapter,
            url=source.url,
            status=f"blocked_{exc.challenge.kind}",
            acquisition_mode=source.acquisition_mode,
            document_strategy=source.document_strategy,
            source_health=f"blocked_{exc.challenge.kind}",
            error_message=str(exc),
            operator_action=exc.challenge.operator_action,
        )
        update_source_health_from_result(source, result)
        return result
    except Exception as exc:
        run.status = "failed"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        audit(db, "scraper_run.failed", "scraper_run", run.id, {"source": source.name, "error": str(exc)})
        result = SourceRunResult(
            source_name=source.name,
            adapter=source.adapter,
            url=source.url,
            status="failed",
            acquisition_mode=source.acquisition_mode,
            document_strategy=source.document_strategy,
            source_health="failed",
            error_message=str(exc),
            operator_action=source.operator_action or DEFAULT_OPERATOR_ACTIONS["failed"],
        )
        update_source_health_from_result(source, result)
        return result

    preexisting_duplicates = existing_tender_count(db, source.name, listings)
    if not listings:
        run.status = "no_records"
        run.records_found = 0
        run.records_inserted = 0
        run.error_message = "Public source was reachable, but no parseable tender rows were found."
        run.finished_at = datetime.now(UTC)
        result = SourceRunResult(
            source_name=source.name,
            adapter=source.adapter,
            url=source.url,
            status="no_records",
            acquisition_mode=source.acquisition_mode,
            document_strategy=source.document_strategy,
            source_health="no_records",
            error_message=run.error_message,
            operator_action=source.operator_action or DEFAULT_OPERATOR_ACTIONS["no_records"],
        )
        update_source_health_from_result(source, result)
        audit(db, "scraper_run.no_records", "scraper_run", run.id, {"source": source.name})
        return result

    inserted = 0
    for listing in listings:
        if insert_listing(db, source, listing):
            inserted += 1
    duplicates = len(listings) - inserted

    run.status = "success"
    run.records_found = len(listings)
    run.records_inserted = inserted
    run.finished_at = datetime.now(UTC)
    audit(db, "scraper_run.completed", "scraper_run", run.id, {"source": source.name, "inserted": inserted})
    result = SourceRunResult(
        source_name=source.name,
        adapter=source.adapter,
        url=source.url,
        acquisition_mode=source.acquisition_mode,
        document_strategy=source.document_strategy,
        source_health="reachable",
        status="success",
        records_found=len(listings),
        records_inserted=inserted,
        duplicates=max(duplicates, preexisting_duplicates),
        sample=listings[:5],
        operator_action=source.operator_action or DEFAULT_OPERATOR_ACTIONS["success"],
    )
    update_source_health_from_result(source, result)
    return result
