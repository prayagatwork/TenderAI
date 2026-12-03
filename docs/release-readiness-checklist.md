# Industry release-candidate checklist

TenderAI is a release candidate until every required evidence item below is attached to a named release. “Implemented” means the control exists in code; it does not mean it has been operated successfully at buyer scale.

## Evidence index

| Gate | Required evidence | Release blocker |
| --- | --- | --- |
| Build provenance | Source commit, signed image/widget digest, SBOM, dependency scans, CI run | Yes |
| Schema | Alembic upgrade/check on clean and production-sized staging databases; backup recovery point | Yes |
| Functional quality | Full API tests, web/widget tests and builds, supported-browser/accessibility results | Yes |
| Document quality | Frozen 200–500 human-reviewed benchmark packet and passing report | Yes for external accuracy claims and broad production |
| Security | Threat model, security review, tenant-isolation/auth/upload/webhook tests, critical/high findings closed or risk-accepted by an authorized owner | Yes |
| Operations | Live dependency checks, dashboards, alerts, on-call, incident exercise, worker recovery test | Yes |
| Resilience | Timed PostgreSQL/object/secret restore rehearsal with achieved RPO/RTO | Yes |
| Identity | Production OIDC claims, local user lifecycle, RBAC matrix, partner credential custody and recertification | Yes |
| Data governance | DPA, residency, retention, legal hold, deletion, subprocessor and benchmark-corpus approvals | Yes |
| Integration | Sandbox API/widget/webhook contract tests and partner sign-off | Yes |
| Product value | Pilot event completeness, analyst time, paid conversion and mature outcome report | Required before making ROI/market-fit claims |

## Code-level release checks

Run from a clean checkout with pinned lock/install inputs:

```bash
./scripts/verify.sh

cd apps/widget
npm ci
npm test
npm run build
npm audit --audit-level=high

cd ../api
alembic -c alembic.ini check
```

Also rehearse `upgrade head` from the last production revision and a fresh database. Verify the immutable snapshot/audit triggers exist in PostgreSQL, not only SQLite tests.

## Production configuration checks

- `ENVIRONMENT=production`; PostgreSQL; strict host list; exact HTTPS CORS origins.
- API docs and legacy API disabled.
- OIDC issuer/audience/JWKS exact-host allowlist and issuer/subject-bound local users tested.
- Independent random identity pepper, widget key, storage key/version, webhook key, and keyed-audit signing key/ring.
- S3/KMS private bucket and least-privilege role; no production local object storage.
- ClamAV available with fresh signatures; scanner errors quarantine.
- Redis reachable and fail-closed behavior monitored.
- Exact webhook host allowlist and egress firewall.
- Trusted proxy addresses, TLS/WAF/body limits, centralized redacted logs.
- Database/object/secret backups and tested restoration.

Require API startup controls and `/ready` to pass. The route probes PostgreSQL, Redis, ClamAV, and S3 and returns HTTP 503 on failure; separate synthetics still verify OIDC login/JWKS, malware-signature freshness, KMS operations, and webhook egress.

## Product acceptance checks

- Source-cited document analysis is visibly distinct from metadata-only readiness.
- Exact financial amounts, comparators, periods, and source locators are human-reviewed.
- Low-confidence, approximate, conflicting, and unsupported conclusions route to a reviewer.
- Workspaces persist tasks, comments, approvals, reminders, reviews, exports, and state transitions.
- Partner widget uses a BFF or short-lived exact-origin session; no service secret reaches browser code.
- Webhooks are allowlisted, signed, replay-bounded, deduplicated, retried, and metered.
- Outcome events are idempotent and reconciled to analysis, payment, submission, and procurement systems.
- Final filing remains a human action on the official portal.

## Launch decision

The release approver records one of four decisions:

- **No-go:** a release blocker is missing or failed.
- **Remediate and rerun:** fix the versioned candidate and regenerate affected evidence.
- **Restricted pilot:** named tenants, bounded data/volume, mandatory human review, heightened monitoring, and no unproven external claims.
- **Production:** all contractual gates passed for the named scope; residual risks have owners and expiry dates.

Do not convert a restricted-pilot waiver into a general production claim. A buyer-specific acceptance applies only to the documented corpus, languages, formats, use cases, volumes, environment, and period.

## Rollback triggers

Pause or roll back immediately for:

- confirmed/suspected cross-tenant data access or authorization bypass;
- object decryption/integrity failure, malicious-file release, or broken audit/snapshot chain;
- migration corruption or unrecoverable write incompatibility;
- material critical-clause regression against the accepted benchmark;
- leaked production service/signing/encryption credential;
- sustained dependency failure that bypasses fail-closed controls;
- unbounded duplicate billing, outcome, or webhook side effects.

Application rollback must preserve a schema-compatible database. Pause workers before database recovery, assess duplicate webhook risk, verify chains and objects, run synthetics, and obtain incident/release approval before resuming writes.

## Claim language

Allowed before the real acceptance run:

> TenderAI includes a benchmark harness with a 200–500 human-reviewed release gate, source locators, exact-threshold checks, and per-format reporting. The buyer corpus study is pending.

Not allowed before evidence exists:

> TenderAI is 95% accurate on 500 tenders.

External security, availability, savings, conversion, and win-rate claims follow the same rule: name the observed sample/window and evidence, or clearly label the value as a target.
