# TenderAI Industry Release

This release turns the current bid-readiness MVP into an OEM product for tender
platforms and bid-consulting teams. The existing `/api` contract remains
available during the transition; production integrations use versioned
`/api/v1` endpoints.

## Status

The codebase is an industry release candidate. The control implementations are
not a substitute for buyer evidence. Production approval remains blocked on the
real 200–500 tender human-reviewed benchmark, production security/restore
evidence, and measured pilot outcomes. Synthetic or unit-test fixtures must
never be reported as that benchmark.

## Product contract

TenderAI owns bidder-specific document intelligence and bid readiness. The host
platform owns tender discovery, customer identity, checkout, and final portal
submission.

```text
host tender + source documents + bidder profile
  -> cited requirements
  -> evidence decisions and reviewer corrections
  -> persisted work order and approvals
  -> exportable bid pack
  -> measured conversion, time saved, and outcome
```

## Eight completed implementation iterations

| Iteration | Product outcome | State |
| ---: | --- | --- |
| 1 | Multi-format native/OCR document ingestion with bounded parsing | Implemented |
| 2 | Exact financial thresholds, source locators, evidence overlay, and 200–500 case benchmark gate | Harness implemented; real reviewed study pending |
| 3 | OIDC/RBAC, partner ownership, encrypted/scanned storage, rate limits, keyed audit, and readiness checks | Implemented; production evidence pending |
| 4 | Versioned `/api/v1`, short-lived exact-snapshot widget sessions, themable React/Web Component, branding and locale contracts | Implemented |
| 5 | Persisted workspaces, tasks, approvals, comments, reminders, human review, and state transitions | Implemented |
| 6 | DOCX/XLSX annexure rendering, expiry automation, signed webhooks, usage metering, and billing quotes | Implemented |
| 7 | Time, accuracy, conversion, revenue, submission, and win/loss outcome scorecards plus commercial packaging | Implemented; paid-pilot evidence pending |
| 8 | Ownership/idempotency hardening, crash-safe outbox, migrations, dependency gates, runbooks, security review, and release verification | Implemented; residual gates documented |

## Release gates

1. Every eligibility conclusion has a document, page/sheet, excerpt, extraction
   method, and confidence value.
2. Production denies anonymous access to workspace, partner, admin, file, and
   outcome data. Tenant identity comes from the authenticated principal.
3. Uploaded files use opaque identifiers, type and size validation, quarantine,
   content hashes, malware scanning, encryption-at-rest support, and attachment
   downloads.
4. Reports are immutable input/output snapshots. Re-analysis creates a new
   version instead of changing historical output.
5. The browser widget receives only a short-lived, scoped session; partner
   secrets never enter browser bundles.
6. Expensive operations are metered and rate-limited. Webhooks are signed and
   delivered through a retryable outbox.
7. Bid work has persisted tasks, assignments, approvals, comments, reminders,
   human-review SLAs, and document-expiry alerts.
8. Accuracy, reviewer time, paid conversion, and bid outcomes are recorded and
   exposed in a pilot scorecard.

## Pilot acceptance target

- A reviewed benchmark contains at least 200 representative tender packages.
- Agreed critical fields meet the buyer-specific precision target; no benchmark
  result is reported without sample count and confidence context.
- Every displayed requirement links to its source citation.
- Median analyst review time improves by at least 50% against the recorded
  baseline during the pilot.
- Tenant-isolation, authorization, upload, rate-limit, webhook-signature, and
  immutable-snapshot tests pass in CI.

## Deliberate boundary

TenderAI does not bypass CAPTCHA, OTP, DSC, login walls, or official procurement
controls, and it does not auto-submit a bid. Final submission remains a human
controlled handoff.

## Release documents

- [Enterprise architecture](architecture.md)
- [Deployment and operations runbook](enterprise-deployment-runbook.md)
- [Partner widget/API/webhook guide](partner-integration-guide.md)
- [Benchmark annotation guide](benchmark-annotation-guide.md)
- [Pilot outcome measurement](pilot-outcome-measurement.md)
- [Release-readiness checklist](release-readiness-checklist.md)
