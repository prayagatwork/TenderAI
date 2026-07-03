# TenderAI Enterprise

TenderAI Enterprise is an AI-assisted bid execution platform for companies that manage public tender opportunities. It is designed to go beyond tender discovery by helping teams decide whether they can bid, identify missing evidence, prepare document packs, and hand off work to official procurement portals with auditability.

## Product Positioning

TenderAI is not intended to be another tender listing website. The platform is an enterprise bid desk for repeat bidders that need document memory, tender-specific extraction, readiness scoring, and operational workflows.

Core idea:

```text
Tender listing -> Tender detail extraction -> Company readiness check -> Evidence matrix -> Bid pack -> Official portal handoff
```

## How TenderAI Is Different

- Company document vault: stores reusable company documents such as GST, PAN, EPFO, ESIC, turnover, experience, solvency, affidavits, and certifications.
- Tender-to-company matching: compares tender requirements against the company's actual available evidence.
- On-demand detail extraction: performs deeper extraction only when a user opens a tender and runs detail extraction.
- Source document handling: downloads tender PDFs/XLS files where possible and caches them for browser-local access.
- Evidence matrix: shows matched, missing, weak, expired, and low-confidence documents.
- Bid pack workflow: prepares a structured submission checklist and document handoff manifest.
- Official portal handoff: keeps users connected to the government portal for final submission while reducing duplicate work.
- Audit and provenance: retains source URLs, extraction confidence, and report provenance for enterprise review.

## Current Implementation

This repository contains a working local MVP with:

- FastAPI backend with SQLAlchemy models and routers.
- Local SQLite database by default, with PostgreSQL-ready configuration through `DATABASE_URL`.
- Seed ingestion from the CPPP prototype data.
- Tender queue, tender detail extraction, document metadata, and match report APIs.
- React and TypeScript frontend for the enterprise bid desk.
- Command center, company vault, reports, admin surfaces, tender detail page, and document handling flows.
- Dockerfiles and local development helpers.

## Repository Structure

```text
apps/api/        FastAPI service, database models, routers, matching, seed data, extraction logic
apps/web/        React + TypeScript Vite frontend
data/            Source registry and local data configuration
dryrun0/         CPPP prototype and sample source data
infra/           Docker Compose and local infrastructure files
scripts/         Developer helper scripts
output/          Generated local artifacts, ignored by git
```

## Prerequisites

- Python 3.12+
- Node.js 20+
- npm

## Run The API

```bash
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check:

```bash
curl http://127.0.0.1:8000/health
```

API docs:

```text
http://127.0.0.1:8000/docs
```

## Run The Web App

```bash
cd apps/web
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open:

```text
http://127.0.0.1:5173/
```

If the API is running somewhere else, set:

```bash
VITE_API_URL=http://127.0.0.1:8000 npm run dev
```

## Useful API Endpoints

```text
GET  /health
GET  /api/tenders
GET  /api/tenders/{tender_id}
POST /api/tenders/{tender_id}/extract-detail
GET  /api/tenders/{tender_id}/documents/{document_index}/download
GET  /api/companies
POST /api/reports/check-match
GET  /api/admin/metrics
GET  /api/admin/scraper-runs
POST /api/admin/ingest/sample
```

## Development Notes

- The API seeds local data on first startup.
- Local SQLite files are ignored by git.
- Vite build output, Node modules, Python virtual environments, generated screenshots, and browser artifacts are ignored by git.
- Official eProcure links may expire because they are session-based. TenderAI handles this by running targeted extraction and caching fetched documents where possible.
- The platform must not bypass CAPTCHA, login walls, DSC flows, or official procurement access controls.

## Enterprise Guardrails

- Preserve source URLs and document provenance.
- Treat extraction confidence as advisory, not absolute truth.
- Keep final bid submission inside the official procurement portal flow.
- Use tenant isolation before production deployment.
- Add authentication, authorization, managed PostgreSQL, object storage, malware scanning, OCR workers, and background jobs before public production use.

## Git Setup

A root `.gitignore` is included for generated files and local runtime artifacts.

If this folder is not already a git repository:

```bash
git init
git add .
git commit -m "Initial TenderAI enterprise platform"
```
