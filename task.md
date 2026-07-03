# Task: Build AI Tender Intelligence and Bid Readiness Platform

## Objective

Build an enterprise-ready platform that helps businesses discover relevant tenders, understand eligibility, manage tender documents, check bid readiness, and improve their chance of winning.

The product should not be only a tender listing website. It should become an intelligent bid desk:

> Find tenders, explain fit, detect missing documents, compare past winners, and help prepare bid responses.

## Core User Workflow

1. User creates company profile.
2. User uploads company documents into a secure document vault.
3. Platform ingests tenders daily from configured public sources.
4. User searches or receives matched tenders.
5. User opens tender detail page.
6. User clicks "Check Match".
7. Platform compares tender requirements against company profile and uploaded documents.
8. Platform returns:
   - eligibility status
   - missing documents
   - weak documents
   - bid readiness score
   - deadline risk
   - financial/experience/technical fit
   - improvement recommendations
   - similar past awards and winners

## MVP Scope

Build the first paid-pilot MVP with:

- Config-driven scraper framework.
- CPPP source adapter.
- One additional source adapter.
- PostgreSQL database.
- Tender list page.
- Tender detail page.
- Company profile.
- Company document upload.
- Tender document parsing.
- AI tender summary.
- AI eligibility and missing document extraction.
- Bid readiness score.
- Basic match report.
- CSV export/import.
- Admin view for scraper health.

## Enterprise Scope

Enterprise-ready product should include:

- Multiple source adapters.
- Scheduled ingestion.
- Retry and failure handling.
- Duplicate detection.
- Raw source archival.
- Tender document storage.
- PDF/Excel/OCR parsing.
- AI extraction with confidence scores.
- Audit trail for every AI recommendation.
- Secure multi-tenant document vault.
- Role-based access control.
- Team collaboration.
- Alerts by email and WhatsApp.
- Past award intelligence.
- Similar tender matching.
- Subscription billing.
- Human review/consultant workflow.
- Monitoring, logs, backups, and disaster recovery.

## Non-Negotiable Principles

- Do not bypass CAPTCHA or access controls.
- Always preserve original source links.
- Store raw source files for auditability.
- Every extracted field should have source provenance where possible.
- AI output must be advisory, not a legal guarantee.
- Security and privacy must be designed from day one.
- Build source-specific adapters instead of one brittle universal scraper.

