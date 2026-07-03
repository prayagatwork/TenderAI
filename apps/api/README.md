# TenderAI API

FastAPI service for tender ingestion, company document vault metadata, bid-readiness matching, scraper health, and audit logs.

## Local Run

```bash
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

The API seeds itself from `dryrun0/cppp_enriched_latest_tenders.csv` on first startup.

## Core Endpoints

- `GET /health`
- `GET /api/admin/metrics`
- `GET /api/tenders`
- `GET /api/companies`
- `POST /api/reports/check-match`
- `GET /api/admin/scraper-runs`
- `POST /api/admin/ingest/sample`

## Notes

- SQLite is the default for local development.
- Use PostgreSQL for shared or production environments.
- Scraping policy follows the project rule: no CAPTCHA bypass, preserve source URLs, retain raw/source evidence.
