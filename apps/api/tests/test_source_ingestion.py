import json
from pathlib import Path

from app.adapters.base import TenderListing
from app.adapters.generic import GenericTenderListingAdapter
from app.adapters.json_api import PublicJsonTenderAdapter
from app.models import TenderSource
from app.services.source_ingestion import (
    SourceConfig,
    insert_listing,
    load_source_configs,
    sync_source_registry,
)


SAMPLE_GENERIC_HTML = """
<html>
  <body>
    <table>
      <tr><th>Tender</th><th>Reference</th><th>Closing Date</th><th>Opening Date</th></tr>
      <tr>
        <td><a href="/notice/1">1. Tender for facility maintenance</a></td>
        <td>ABC/2026/001</td>
        <td>31-Dec-2099</td>
        <td>01-Jan-2100</td>
      </tr>
      <tr>
        <td><a href="/notice/2">2. RFP for civil work</a></td>
        <td>ABC/2026/002</td>
        <td>30-Dec-2099</td>
        <td>01-Jan-2100</td>
      </tr>
    </table>
  </body>
</html>
"""


def test_load_source_configs_from_yaml(tmp_path: Path):
    registry = tmp_path / "sources.yaml"
    registry.write_text(
        """
sources:
  - name: Example Tender Board
    type: html
    adapter: generic_table
    url: https://example.gov/tenders
    enabled: true
""",
        encoding="utf-8",
    )

    configs = load_source_configs(registry)

    assert len(configs) == 1
    assert configs[0].name == "Example Tender Board"
    assert configs[0].adapter == "generic_table"


def test_generic_adapter_parses_multiple_listing_rows():
    adapter = GenericTenderListingAdapter("https://example.gov/tenders", "Example Tender Board")

    listings = adapter.parse_listing(SAMPLE_GENERIC_HTML)

    assert len(listings) == 2
    assert listings[0].title == "Tender for facility maintenance"
    assert listings[0].reference_number == "ABC/2026/001"
    assert listings[0].detail_url == "https://example.gov/notice/1"


def test_json_api_adapter_parses_nested_feed_payload():
    adapter = PublicJsonTenderAdapter("https://eprocure.gov.in/api/tenders", "CPPP Public Feed")
    payload = {
        "data": {
            "items": [
                {
                    "tenderTitle": "Supply of pumps",
                    "bidNo": "JSON/2026/001",
                    "bidEndDate": "31-Dec-2099",
                    "links": {"detail_url": "/notice/json-1"},
                },
                {
                    "tenderTitle": "Road maintenance package",
                    "bidNo": "JSON/2026/002",
                    "openingDate": "01-Jan-2100",
                    "url": "https://eprocure.gov.in/notice/json-2",
                },
            ]
        }
    }

    listings = adapter.parse_listing(json.dumps(payload))

    assert len(listings) == 2
    assert listings[0].title == "Supply of pumps"
    assert listings[0].reference_number == "JSON/2026/001"
    assert listings[0].closing_date == "31-Dec-2099"
    assert listings[0].detail_url == "https://eprocure.gov.in/notice/json-1"


def test_sync_registry_and_insert_listing(client):
    from app.db.session import SessionLocal

    config = SourceConfig(
        name="Example Tender Board",
        adapter="generic_table",
        url="https://example.gov/tenders",
    )
    listing = TenderListing(
        source_portal="Example Tender Board",
        listing_type="latest_tender",
        title="Tender for facility maintenance",
        reference_number="ABC/2026/001",
        closing_date="31-Dec-2099",
        bid_opening_date="01-Jan-2100",
        detail_url="https://example.gov/notice/1",
        source_url="https://example.gov/tenders",
    )

    with SessionLocal() as db:
        sources = sync_source_registry(db, [config])
        db.commit()
        source = db.get(TenderSource, sources[0].id)
        assert source is not None
        assert source.name == "Example Tender Board"
        assert insert_listing(db, source, listing) is True
        assert insert_listing(db, source, listing) is False
        db.commit()

    tenders = client.get("/api/tenders?q=ABC/2026/001").json()
    assert tenders["total"] == 1


def test_admin_sources_sync_and_ad_hoc_dry_run_validation(client):
    sync_response = client.post("/api/admin/sources/sync")
    assert sync_response.status_code == 200
    assert any(source["name"] == "CPPP eProcure" for source in sync_response.json())

    dry_run = client.post(
        "/api/admin/sources/dry-run",
        json={
            "name": "Invalid Local Source",
            "adapter": "generic_table",
            "url": "http://127.0.0.1/tenders",
            "max_records": 25,
        },
    )
    assert dry_run.status_code == 200
    assert dry_run.json()["status"] == "failed"
    assert "Source host is not allowlisted" in dry_run.json()["error_message"]


def test_admin_ingest_sources_reports_feed_capacity(client, monkeypatch):
    from app.services import source_ingestion

    def fake_fetch_source_listings(config: SourceConfig, max_records: int = 100):
        return [
            TenderListing(
                source_portal=config.name,
                listing_type="latest_tender",
                title="Tender for water treatment",
                reference_number="CAPACITY/2026/001",
                closing_date="31-Dec-2099",
                bid_opening_date="01-Jan-2100",
                detail_url=f"{config.url}?id=1",
                source_url=config.url,
            ),
            TenderListing(
                source_portal=config.name,
                listing_type="latest_tender",
                title="Tender for road maintenance",
                reference_number="CAPACITY/2026/002",
                closing_date="31-Dec-2099",
                bid_opening_date="01-Jan-2100",
                detail_url=f"{config.url}?id=2",
                source_url=config.url,
            ),
        ][:max_records]

    monkeypatch.setattr(source_ingestion, "fetch_source_listings", fake_fetch_source_listings)

    response = client.post(
        "/api/admin/ingest/sources",
        json={"source_names": ["CPPP eProcure"], "max_records_per_source": 2},
    )

    assert response.status_code == 201
    result = response.json()[0]
    assert result["status"] == "success"
    assert result["records_found"] == 2
    assert result["records_inserted"] == 2
    assert result["duplicates"] == 0


def test_admin_import_tenders_ingests_and_deduplicates_operator_feed(client):
    payload = {
        "source_name": "Operator CPPP Import",
        "source_url": "https://eprocure.gov.in/eprocure/operator-feed",
        "records": [
            {
                "title": "Imported tender for electrical works",
                "reference_number": "IMPORT/2026/001",
                "closing_date": "31-Dec-2099",
                "detail_url": "https://eprocure.gov.in/eprocure/app?component=view&page=FrontEndTenderDetails&id=import-1",
            },
            {
                "title": "Imported tender for facility operations",
                "reference_number": "IMPORT/2026/002",
                "closing_date": "30-Dec-2099",
                "detail_url": "/eprocure/app?component=view&page=FrontEndTenderDetails&id=import-2",
            },
        ],
    }

    response = client.post("/api/admin/ingest/import", json=payload)

    assert response.status_code == 201
    result = response.json()
    assert result["status"] == "success"
    assert result["records_found"] == 2
    assert result["records_inserted"] == 2
    assert result["duplicates"] == 0

    duplicate_response = client.post("/api/admin/ingest/import", json=payload)

    assert duplicate_response.status_code == 201
    duplicate_result = duplicate_response.json()
    assert duplicate_result["records_inserted"] == 0
    assert duplicate_result["duplicates"] == 2

    tenders = client.get("/api/tenders?q=IMPORT/2026/001").json()
    assert tenders["total"] == 1
