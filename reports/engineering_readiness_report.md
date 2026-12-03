# TenderAI Engineering Readiness Report

> **Superseded historical assessment (2026-07-04).** The authentication, migration, worker, storage, audit, and tenancy gaps below were reassessed in the 2026-07-10 industry release candidate. Use [the current release checklist](../docs/release-readiness-checklist.md) and [security review](../security_best_practices_report.md) for decisions.

Date: 2026-07-04

## Executive Summary

TenderAI is no longer shaped like a school project after this pass: it now has real backend tests, CI, stricter API validation, safer outbound fetching, production-oriented API settings, a hardened frontend URL path, Docker improvements, and a source acquisition control plane. It is suitable for an investor demo or technical diligence conversation as an enterprise MVP.

It is not yet a production SaaS. The remaining blockers are authentication/authorization, proper migrations, background workers, managed storage, observability, tenant isolation enforced by real user identity, and a production deployment reference architecture.

Overall engineering readiness after fixes: 7.5/10 for VC demo readiness, 6.0/10 for production SaaS readiness.

## Verification Results

- API syntax/import check: passed.
- Backend tests: 22 passed.
- Web production build: passed.
- npm high-severity audit: 0 vulnerabilities found.
- Live public-source ingestion: CPPP direct public HTML probe found 20 records; enabled ingestion inserted 16 fresh records.
- Current local index after ingestion: 45 tenders, 7 configured sources, 1 reachable public source, 6 fallback/manual sources, 0 blocked sources.
- Docker compose validation: not run locally because Docker is not installed in this environment.

## Five Review Iterations

| Iteration | Focus | Findings | Fixes Applied |
| --- | --- | --- | --- |
| 1 | Baseline automation | Web build passed, npm audit was clean, backend tests were absent. | Added test dependencies and a formal verification path. |
| 2 | Backend hardening | API had permissive CORS, docs always enabled, no trusted-host checks, no readiness probe, loose write schemas. | Added production-aware settings, security headers, `TrustedHostMiddleware`, `/ready`, strict Pydantic write models, and tenant-scoped company/report reads. |
| 3 | Domain correctness | Matching rules and API flows were untested. | Added 10 backend tests covering health/readiness, seeded API flow, validation, matching, deadline risk, and outbound URL safety. |
| 4 | Frontend and deployment | `TenderDetailPage` had a conditional hook-order bug; external tender URLs were not constrained; Docker builds were not reproducible. | Fixed hook order, added safe URL helpers, validated API base URL, added CSP fallback, switched Docker web build to `npm ci`, added nginx headers, and made API container non-root. |
| 5 | Workflow and reporting | No CI or single verification script existed. | Added GitHub Actions CI, `scripts/verify.sh`, README verification docs, and this readiness report. |

## Source Acquisition Layer

The platform now treats source acquisition as an explicit governed workflow:

- CPPP eProcure is enabled for bounded public HTML extraction and detail-page document discovery.
- GeM, IREPS, MSTC, nProcure, MahaTenders, and Operator Tender Feed are registered as source routes with acquisition mode, document strategy, health status, and operator action.
- Blocked, CAPTCHA, stale-session, empty-payload, and rate-limited responses fail closed with operator-readable remediation.
- Operator import is a first-class fallback path for official alerts, CSVs, email feeds, newspapers, and partner feeds while preserving source links.
- The Admin UI now shows automatic candidates, fallback channels, source health, last records found, access policy posture, and ingestion run history.

## Strengths

- Clear enterprise workflow: tender discovery, extraction, company evidence, readiness report, bid handoff.
- Good domain guardrails around official portal handoff and no CAPTCHA/login bypass.
- FastAPI/React architecture is understandable and demo-friendly.
- Seed data and local Docker compose make the MVP easy to run.
- Matching reports preserve provenance and advisory model versioning.

## Remaining Production Gaps

1. Authentication and authorization are still absent. Current tenant filtering is a pilot boundary, not real user security.
2. Database lifecycle uses `create_all`; production needs Alembic migrations.
3. Scraping/detail extraction runs synchronously in request handlers; production needs queued workers, retries, rate limits, and monitoring.
4. Company document storage is metadata-only; production needs object storage, malware scanning, file type verification, retention policy, and audit trails.
5. Observability is minimal; add structured logs, metrics, tracing, error reporting, and runbooks.
6. No IaC or cloud deployment topology exists yet.
7. No E2E/browser tests exist for the bid handoff and document-cache flows.
8. Only CPPP is validated for direct public extraction; other portals need dedicated adapter validation, official feeds, or operator workflows.

## Verdict

Engineering verdict: investor-demo ready after these fixes, but not production ready. The codebase now shows disciplined architecture and verification, but the production control plane still needs authentication, migrations, workers, storage, and observability before handling real customer data.
