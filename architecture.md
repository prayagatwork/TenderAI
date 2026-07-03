# Technical Architecture

## High-Level Architecture

```text
Source Config
    -> Scheduler
    -> Source Adapter
    -> Raw Storage
    -> Parser
    -> Normalizer
    -> PostgreSQL
    -> Tender API
    -> Web App
    -> AI Match Engine
    -> Reports and Alerts
```

## Source Config

Use a YAML or JSON file to define tender sources.

Example:

```yaml
sources:
  - name: cppp
    type: html
    adapter: cppp
    url: https://eprocure.gov.in/eprocure/app
    frequency: daily
    enabled: true

  - name: gem
    type: html
    adapter: gem
    url: https://bidplus.gem.gov.in/all-bids
    frequency: daily
    enabled: false
```

## Scraper Design

Do not write one universal scraper. Use source-specific adapters.

Each adapter should implement:

```text
fetch_listing_pages()
parse_listing()
fetch_detail_page()
parse_detail()
find_documents()
download_documents()
normalize()
```

## Database Tables

Minimum tables:

```text
tender_sources
tenders
tender_documents
tender_corrigendums
tender_awards
companies
company_documents
company_profiles
tender_company_matches
match_reports
scraper_runs
scraper_errors
users
teams
audit_logs
```

## Tender Fields

Core fields:

```text
source
source_url
tender_id
reference_number
title
buyer_organisation
buyer_department
tender_type
tender_category
product_category
work_description
location
pincode
tender_value
earnest_money_deposit
tender_fee
published_date
submission_deadline
bid_opening_date
period_of_work
required_documents
document_links
status
```

## Document Processing

Supported file types:

- PDF
- scanned PDF
- Excel
- Word
- ZIP
- images

Processing pipeline:

```text
file upload/download
    -> virus scan
    -> text extraction
    -> OCR if needed
    -> chunking
    -> metadata extraction
    -> AI structured extraction
    -> confidence scoring
    -> storage with provenance
```

## AI Components

AI modules:

- tender summarizer
- eligibility extractor
- required document extractor
- company document classifier
- missing document checker
- bid readiness scorer
- similar tender matcher
- past award analyzer
- proposal draft assistant

## Enterprise Requirements

- Multi-tenant architecture.
- Role-based access control.
- Encryption at rest.
- Encryption in transit.
- Audit logs.
- Secure document storage.
- Backups.
- Monitoring.
- Rate limits.
- Scraper health dashboard.
- Manual override for bad extraction.
- Human review workflow.

## Recommended Stack

Backend:

- Python FastAPI
- PostgreSQL
- SQLAlchemy
- Alembic
- Redis
- Celery or RQ
- Playwright for dynamic pages
- BeautifulSoup/lxml for HTML parsing
- pdfplumber/PyMuPDF for PDFs
- Tesseract or cloud OCR for scanned documents

Frontend:

- React
- TypeScript
- Tailwind or Ant Design
- TanStack Query
- TanStack Table

Storage:

- S3-compatible object storage
- Local storage only for development

AI:

- OpenAI API for extraction and reasoning
- Structured JSON outputs
- Confidence scoring
- Human-review fallback

Deployment:

- Docker
- AWS, Render, Railway, or DigitalOcean for MVP
- AWS ECS/RDS/S3 for enterprise

