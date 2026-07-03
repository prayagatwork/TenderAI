from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Company, CompanyDocument, ScraperRun, Tender, TenderDocument, TenderSource, Tenant, User
from app.services.audit import audit


def value(row: dict[str, str], key: str) -> str:
    return (row.get(key) or "").strip()


def ensure_seed_data(db: Session) -> None:
    settings = get_settings()
    source = db.scalar(select(TenderSource).where(TenderSource.name == "CPPP eProcure"))
    if source is None:
        source = TenderSource(
            name="CPPP eProcure",
            adapter="cppp",
            source_type="html",
            url="https://eprocure.gov.in/eprocure/app",
            frequency="daily",
            enabled=True,
        )
        db.add(source)
        db.flush()

    tenant = db.scalar(select(Tenant).where(Tenant.slug == "pilot-msme"))
    if tenant is None:
        tenant = Tenant(name="Pilot MSME Workspace", slug="pilot-msme", plan="enterprise-trial")
        db.add(tenant)
        db.flush()
        db.add(User(tenant_id=tenant.id, email="admin@tenderai.local", full_name="TenderAI Admin", role="owner"))
        company = Company(
            tenant_id=tenant.id,
            name="Avinya Infra Services",
            legal_name="Avinya Infra Services Private Limited",
            industry="Civil Works",
            location="Delhi NCR",
            gstin="07AAECA0000A1Z5",
            pan="AAECA0000A",
            annual_turnover_inr="250000000",
            years_experience=7,
            capabilities="civil maintenance, road repairs, manpower deployment, facility services",
            certifications="GST, EPFO, ESIC, ISO 9001",
        )
        db.add(company)
        db.flush()
        for doc_type, file_name in [
            ("GST Registration", "gst_registration.pdf"),
            ("PAN Card", "pan_card.pdf"),
            ("EPFO Registration", "epfo_certificate.pdf"),
            ("ESIC Registration", "esic_certificate.pdf"),
            ("Experience Certificate", "similar_work_experience.pdf"),
            ("Turnover Certificate", "ca_turnover_certificate.pdf"),
            ("Tender Acceptance Letter", "tender_acceptance_template.pdf"),
            ("Affidavit Undertaking", "notarized_affidavit.pdf"),
        ]:
            db.add(CompanyDocument(company_id=company.id, document_type=doc_type, file_name=file_name))
        audit(db, "tenant.seeded", "tenant", tenant.id, {"workspace": tenant.slug})

    if db.scalar(select(func.count(Tender.id))) == 0:
        inserted = seed_tenders_from_csv(db, settings.resolved_seed_csv_path, source.id)
        db.add(
            ScraperRun(
                source_id=source.id,
                status="success",
                records_found=inserted,
                records_inserted=inserted,
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
            )
        )
        audit(db, "tenders.seeded", "tender", metadata={"count": inserted, "path": str(settings.resolved_seed_csv_path)})

    db.commit()


def seed_tenders_from_csv(db: Session, path: Path, source_id: int) -> int:
    if not path.exists():
        return 0

    inserted = 0
    with path.open(newline="", encoding="utf-8") as csv_file:
        for row in csv.DictReader(csv_file):
            tender_external_id = value(row, "tender_id") or value(row, "reference_number")
            if not tender_external_id:
                continue
            if db.scalar(select(Tender).where(Tender.tender_id == tender_external_id)):
                continue
            tender = Tender(
                source_id=source_id,
                source_portal=value(row, "source_portal") or "CPPP eProcure",
                source_url=value(row, "source_url"),
                detail_url=value(row, "detail_url"),
                listing_type=value(row, "listing_type") or "latest_tender",
                tender_id=tender_external_id,
                reference_number=value(row, "reference_number"),
                title=value(row, "title"),
                buyer_organisation=value(row, "buyer_organisation"),
                buyer_department=value(row, "buyer_department"),
                tender_type=value(row, "tender_type"),
                tender_category=value(row, "tender_category"),
                product_category=value(row, "product_category"),
                work_description=value(row, "work_description"),
                location=value(row, "location"),
                pincode=value(row, "pincode"),
                tender_value_inr=value(row, "tender_value_inr"),
                emd_amount_inr=value(row, "emd_amount_inr"),
                tender_fee_inr=value(row, "tender_fee_inr"),
                published_date=value(row, "published_date"),
                submission_deadline=value(row, "bid_submission_end_date") or value(row, "closing_date"),
                bid_opening_date=value(row, "bid_opening_date"),
                period_of_work_days=value(row, "period_of_work_days"),
                required_documents=value(row, "required_documents"),
                document_names=value(row, "document_names"),
                document_links=value(row, "document_links"),
            )
            db.add(tender)
            db.flush()
            names = [item.strip() for item in (tender.document_names or "").split("|") if item.strip()]
            links = [item.strip() for item in (tender.document_links or "").split("|") if item.strip()]
            for index, name in enumerate(names[:20]):
                db.add(
                    TenderDocument(
                        tender_id=tender.id,
                        name=name,
                        url=links[index] if index < len(links) else "",
                        file_type=name.rsplit(".", 1)[-1].lower() if "." in name else "",
                        extraction_status="indexed",
                    )
                )
            inserted += 1
    return inserted
