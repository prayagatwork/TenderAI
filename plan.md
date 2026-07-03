# Product Plan

## Phase 1: Validation MVP - 3 to 4 Weeks

### Week 1: Data Foundation

- Create backend service.
- Set up PostgreSQL schema.
- Build source configuration file.
- Build scraper scheduler.
- Build CPPP adapter.
- Store raw HTML snapshots.
- Normalize tender fields into database.
- Export enriched tender CSV.

### Week 2: Product Interface

- Build tender list page.
- Build tender detail page.
- Add filters:
  - location
  - buyer
  - category
  - value
  - deadline
  - earnest money deposit
- Add company profile.
- Add document upload.
- Add secure file storage.

### Week 3: AI Match Checker

- Parse tender documents.
- Extract required documents.
- Extract eligibility rules.
- Compare tender requirements with company profile.
- Compare required documents with uploaded files.
- Generate bid readiness report.
- Show missing/weak documents.
- Add explainable match score.

### Week 4: Pilot Readiness

- Add admin scraper dashboard.
- Add manual tender upload fallback.
- Add email/WhatsApp alert prototype.
- Add exportable PDF report.
- Improve parsing errors and retries.
- Deploy pilot environment.
- Test with 5 to 10 real businesses.

## Phase 2: Paid Pilot - 6 to 8 Weeks

- Add 3 to 5 tender source adapters.
- Add background worker queue.
- Add document OCR.
- Add company document vault.
- Add role-based team access.
- Add payment/subscription structure.
- Add saved searches and alerts.
- Add tender recommendation feed.
- Add better scoring model.
- Add human-review workflow.

## Phase 3: Enterprise V1 - 3 to 4 Months

- Add past award data ingestion.
- Add winner/company intelligence.
- Add similar tender matching.
- Add price benchmarking.
- Add competition/repeated-winner signal.
- Add audit logs.
- Add enterprise security controls.
- Add usage analytics.
- Add billing and invoices.
- Add service-level monitoring.
- Add customer onboarding flow.
- Add consultant marketplace module.

## Build Order

1. Data ingestion.
2. Tender database.
3. Tender list/detail UI.
4. Document upload.
5. AI extraction.
6. Match checker.
7. Reports.
8. Alerts.
9. Past award intelligence.
10. Enterprise controls.

## Initial Customer Segment

Start with one vertical where requirements repeat:

- civil contractors
- CCTV/security system vendors
- manpower agencies
- solar installers
- IT service providers
- medical equipment suppliers

Recommended first wedge: Indian MSMEs that apply to government tenders but do not have a dedicated proposal team.

