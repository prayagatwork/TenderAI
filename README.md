# TenderAI Bid Readiness Engine

TenderAI is an AI bid-readiness and document automation engine for existing tender platforms. It is designed for buyers such as Classic Tender, TenderTiger-style products, and consultant-led tender portals that already have tender listings, tender detail pages, and source documents, but need an AI layer for bidder-specific readiness decisions and paid bid-support workflows.

## Release status

This repository is an **industry release candidate**, not a certified production release. The enterprise v1 API, secure storage, workflow, widget, webhooks, billing, outcomes, audit chains, and benchmark harness are implemented. Broad production and external accuracy/ROI claims remain gated on a real 200–500 tender human-reviewed benchmark, production infrastructure/security evidence, restore rehearsal, and a measured buyer pilot.

Start with:

- [Enterprise architecture](docs/architecture.md)
- [Deployment and operations runbook](docs/enterprise-deployment-runbook.md)
- [Partner widget/API/webhook guide](docs/partner-integration-guide.md)
- [Human-reviewed benchmark protocol](docs/benchmark-annotation-guide.md)
- [Pilot outcome measurement](docs/pilot-outcome-measurement.md)
- [Release-readiness checklist](docs/release-readiness-checklist.md)
- [Security best-practices review](security_best_practices_report.md)
- [Buyer and pricing memo](BUYER_MEMO.md)

## Product Positioning

TenderAI is not intended to be another tender listing website. The best acquisition use case is an incumbent tender platform embedding TenderAI beside its existing tender documents to add AI readiness scoring, document-gap intelligence, bid action plans, and assisted bid-pack upsells.

Core idea:

```text
Existing tender detail + documents -> Bidder profile + vault -> AI readiness check -> Evidence matrix -> Bid pack -> Paid support or official portal handoff
```

## How TenderAI Is Different

- Company document vault: stores reusable company documents such as GST, PAN, EPFO, ESIC, turnover, experience, solvency, affidavits, and certifications.
- Tender-to-company matching: compares tender requirements against the company's actual available evidence.
- On-demand detail extraction: performs deeper extraction only when a user opens a tender and runs detail extraction.
- Source document handling: downloads tender PDFs/XLS files where possible and caches them for browser-local access.
- Evidence matrix: shows matched, missing, weak, expired, and low-confidence documents.
- Compliance work order: generates requirement IDs, severity, owner assignment, and next actions for bid teams.
- Bid action plan: turns tender requirements into a prioritized work order for finance, compliance, technical bid, and bid desk owners.
- Bid pack workflow: prepares a structured submission checklist and document handoff manifest.
- White-label readiness API: lets existing tender portals call TenderAI with their own tender and bidder data without adopting TenderAI's database.
- Classic Tender partner API: exposes an embeddable readiness widget payload for existing tender detail pages.
- Tender shortlist and document-gap analytics: ranks bidder-specific tenders and identifies recurring missing evidence that can be sold as readiness packs.
- Official portal handoff: keeps users connected to the government portal for final submission while reducing duplicate work.
- Audit and provenance: retains source URLs, extraction confidence, report provenance, and deterministic readiness fingerprints for enterprise review.

## Current Implementation

This repository contains an industry release candidate with:

- FastAPI backend with SQLAlchemy models and routers.
- Local SQLite database by default, with PostgreSQL-ready configuration through `DATABASE_URL`.
- Seed ingestion from the CPPP prototype data.
- Tender queue, tender detail extraction, document metadata, and match report APIs.
- Stateless and managed bid-readiness APIs for white-label buyer integrations.
- Shortlist, document-gap, portal-handoff, and Markdown brief export workflows.
- React and TypeScript frontend for the enterprise bid desk.
- Command center, company vault, reports, admin surfaces, tender detail page, and document handling flows.
- Dockerfiles and local development helpers.
- Versioned `/api/v1` identity, immutable snapshots, encrypted/scanned object storage, tenant-scoped workflows, usage billing, outcomes, and signed webhooks.
- A white-label React/Web Component widget with Shadow DOM isolation, theming, English/Hindi labels, and a locale registration API.
- A reviewed-benchmark harness with exact INR threshold, period, citation, source-support, latency, and per-format measurements.

## Repository Structure

```text
apps/api/        FastAPI service, database models, routers, matching, seed data, extraction logic
apps/web/        React + TypeScript Vite frontend
apps/widget/     White-label React and Web Component readiness widget
data/            Source registry and local data configuration
dryrun0/         CPPP prototype and sample source data
docs/            Architecture, integration, benchmark, pilot, release, and operations guidance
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
cp .env.example .env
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

New partner integrations use the tenant-scoped `/api/v1` API. The older endpoints below remain a development/migration surface and are disabled by default in production.

```text
GET  /api/v1/identity
POST /api/v1/widget/sessions
POST /api/v1/documents/analyze
POST /api/v1/analyses/readiness
GET  /api/v1/snapshots/{snapshot_id}
GET  /api/v1/workspaces
POST /api/v1/workspaces
POST /api/v1/webhooks
POST /api/v1/outcomes
GET  /api/v1/outcomes/scorecard
GET  /api/v1/billing/quote
GET  /api/v1/benchmarks/latest
```

Legacy/development surface:

```text
GET  /health
GET  /api/tenders
GET  /api/tenders/{tender_id}
POST /api/tenders/{tender_id}/refresh-detail
GET  /api/tenders/{tender_id}/documents/{document_index}/download
GET  /api/companies
POST /api/reports/bid-readiness
POST /api/reports/bid-readiness/batch
POST /api/partner/readiness-check
GET  /api/partner/integration-status
POST /api/reports/check-match
GET  /api/reports/shortlist/{company_id}
GET  /api/reports/document-gaps/{company_id}
POST /api/reports/portal-handoff
GET  /api/reports/{report_id}/brief.md
GET  /api/reports/prompt-contract
GET  /api/reports/integration-contract
GET  /api/admin/metrics
GET  /api/admin/production-readiness
GET  /api/admin/partner-usage
GET  /api/admin/scraper-runs
GET  /api/admin/sources
POST /api/admin/sources/sync
POST /api/admin/sources/dry-run
POST /api/admin/ingest/sources
POST /api/admin/ingest/import
POST /api/admin/ingest/sample
```

## Multi-Source Tender Ingestion

Tender listing sources live in `data/sources.yaml`. The API can sync that registry, run a safe dry-run to estimate public records found, and ingest enabled sources into the shared tender queue.

Supported adapter keys:

- `cppp`: CPPP-specific public listing parser.
- `generic_table`: best-effort parser for simple public HTML tender tables.
- `json_api`: parser for allowlisted public JSON tender feeds and partner feeds.

When a source blocks public automated listing access, use `POST /api/admin/ingest/import` or the Admin operator feed import control to load a bounded JSON payload from an official export, partner feed, or manually reviewed data file. Imported rows are still validated against the source host allowlist and deduplicated before insertion.

Safety behavior:

- CAPTCHA, audio CAPTCHA, block pages, stale sessions, and rate limits fail closed.
- No proxy rotation, CAPTCHA solving, login bypass, DSC bypass, or portal auto-submit logic is implemented.
- New source hosts must be allowlisted through `ALLOWED_SOURCE_HOSTS`.

## Verify The Project

Run the backend tests, frontend production build, and high-severity npm audit:

```bash
./scripts/verify.sh
```

Individual checks:

```bash
cd apps/api
python3.12 -m pip install -r requirements-dev.txt
python3.12 -m pytest
python3.12 -m pip_audit --local

cd ../web
npm ci
npm run build
npm audit --audit-level=high

cd ../widget
npm ci
npm test
npm run build
npm audit --audit-level=high
```

CI is configured in `.github/workflows/ci.yml` with separate API, web, and widget jobs plus migration and dependency-audit gates.

## Development Notes

- The API seeds local data on first startup.
- Local SQLite files are ignored by git.
- Vite build output, Node modules, Python virtual environments, generated screenshots, and browser artifacts are ignored by git.
- Official eProcure links may expire because they are session-based. TenderAI handles this by running targeted extraction and caching fetched documents where possible.
- The platform must not bypass CAPTCHA, login walls, DSC flows, or official procurement access controls.
- Production deployments should set `ENVIRONMENT=production`, strict `ALLOWED_HOSTS`, explicit `CORS_ORIGINS`, managed PostgreSQL, object storage, and edge security headers.
- Enterprise v1 service calls use database-backed, tenant-bound partner API keys; human calls use OIDC. `ADMIN_API_KEY` and `PARTNER_API_KEYS` apply only to the legacy compatibility surface and must not be used for a new v1 integration.
- Partner readiness checks support `Idempotency-Key` so buyer retries can safely replay the original readiness response without duplicate usage rows.
- Partner usage is recorded in an audit ledger and summarized through `GET /api/admin/partner-usage` for buyer account adoption, high-revenue opportunities, LLM usage, and readiness fingerprints.
- Use `GET /api/admin/production-readiness` before a buyer demo to check deployment flags, auth configuration, database posture, docs exposure, source coverage, and portal guardrails.

## Enterprise Guardrails

- Preserve source URLs and document provenance.
- Treat extraction confidence as advisory, not absolute truth.
- Keep final bid submission inside the official procurement portal flow.
- Keep every v1 query, object, report, workflow, usage event, and webhook tenant-scoped.
- Require OIDC/RBAC, managed PostgreSQL, S3/KMS, malware scanning, Redis rate limits, workers, and live operational evidence in production.
- Never claim the 200–500 tender benchmark passed until the retained human-reviewed corpus and report exist.

## Git Setup

A root `.gitignore` is included for generated files and local runtime artifacts.

If this folder is not already a git repository:

```bash
git init
git add .
git commit -m "Initial TenderAI enterprise platform"
```
