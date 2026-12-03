# TenderAI security best-practices review

Assessment date: 2026-07-10  
Scope: FastAPI v1 API, persistence and migrations, document ingestion, identity, widget, webhooks, workflow automation, and JavaScript packages.

## Summary

TenderAI is an industry **release candidate**, not a security certification. The review found no open critical or high-severity code findings after remediation. High-risk authorization, webhook ownership, idempotency/quota, widget binding, environment, OIDC, and dependency findings were fixed and covered by regression tests.

Two medium residual risks remain release gates for broad untrusted multi-tenant production: document parsers still run inside the API process, albeit off the event loop and behind strict bounds; and audit evidence is keyed and append-only in the application database but is not yet externally checkpointed to independent WORM storage. Webhook replay deduplication is also a documented receiver responsibility that must be contract-tested with every buyer.

Validation performed on this working tree:

- API: 179 passed, 1 intentionally skipped against the pinned release dependencies.
- Widget: 21 passed; widget and web production builds passed.
- Fresh Alembic upgrade/check/downgrade passed; immutable snapshot and audit triggers were present.
- `pip check` passed; `pip-audit --local` and both npm audits reported no known vulnerabilities.

## Critical

No critical findings remain open.

## High

### SEC-001 — Cross-partner object authorization

- **Severity:** High
- **Status:** Fixed
- **Evidence:** Partner ownership is included in snapshots and document analyses and enforced on reads in [v1.py](apps/api/app/routers/v1.py#L345), [v1.py](apps/api/app/routers/v1.py#L487), [v1.py](apps/api/app/routers/v1.py#L574), and workspaces in [bid_workflow.py](apps/api/app/services/bid_workflow.py#L56). Database uniqueness includes an explicit ownership namespace in [enterprise.py](apps/api/app/models/enterprise.py#L99). Shared-tenant isolation is exercised in [test_enterprise_v1.py](apps/api/tests/test_enterprise_v1.py#L423).
- **Impact:** A service credential could otherwise read or mutate another integration account's snapshots, analyses, workspaces, usage, or outcome records inside one buyer tenant.
- **Fix:** Added partner ownership columns, scoped queries, namespaced idempotency constraints, 404-style denial, and migration/backfill coverage.
- **Mitigation:** Tenant-wide company master/vault data remains deliberately shared among document-scoped credentials in the same buyer tenant; the architecture and integration contract require separate tenants when legal or contractual isolation is required.
- **False-positive note:** This is not a claim that every partner account is a separate legal tenant. The finding applied to resources explicitly modeled as partner-owned.

### SEC-002 — Cross-partner webhook disclosure

- **Severity:** High
- **Status:** Fixed
- **Evidence:** Event and endpoint ownership are matched before delivery in [webhook_outbox.py](apps/api/app/services/webhook_outbox.py#L398); tenant-global and exact-partner rules are explicit. The migration adds durable ownership in [20260710_0003_webhook_outbox_hardening.py](apps/api/alembic/versions/20260710_0003_webhook_outbox_hardening.py#L20), and cross-owner fan-out tests are in [test_webhook_registry_outbox.py](apps/api/tests/test_webhook_registry_outbox.py#L625).
- **Impact:** Bid, document, billing, or workflow payloads could otherwise be delivered to another partner's endpoint.
- **Fix:** Bound every outbox event to a tenant/partner owner, validated targeted endpoints, limited broadcasts to tenant-global plus exact-owner endpoints, and failed closed on invalid ownership.
- **Mitigation:** Keep tenant-global endpoints restricted to buyer-controlled infrastructure and review their subscriptions quarterly.
- **False-positive note:** Tenant-global delivery is intentional and explicit; it is not equivalent to delivery to a different tenant.

### SEC-003 — Idempotency replay and quota/cost bypass

- **Severity:** High
- **Status:** Fixed
- **Evidence:** Replay resolution occurs first, bounded evidence authorization runs before charging, and quota is then reserved before LLM/CPU work in [v1.py](apps/api/app/routers/v1.py#L377). Reservation uses a locked partner row and durable usage event in [v1.py](apps/api/app/routers/v1.py#L187), backed by a partial unique index in [20260710_0004_identity_ownership_integrity.py](apps/api/alembic/versions/20260710_0004_identity_ownership_integrity.py#L147). Denied work never executes and late compute failures remain metered in [test_enterprise_v1.py](apps/api/tests/test_enterprise_v1.py#L283).
- **Impact:** Replays or concurrent calls could consume expensive analysis without entitlement, duplicate billing, or race past a monthly quota.
- **Fix:** Added pre-compute replay checks, pre-charge reference validation, row locking, atomic reservation, same-key conflict handling, completed/failed usage states, and retained metering after compute begins.
- **Mitigation:** Monitor failed/reserved usage states and 409/429 rates; production uses PostgreSQL, where the locking contract is supported. A retry after a charged compute failure uses a new idempotency key.
- **False-positive note:** SQLite is retained for tests and local development only; production readiness rejects it.

### SEC-004 — Widget session/snapshot binding

- **Severity:** High
- **Status:** Fixed
- **Evidence:** Sessions require a registered exact HTTPS origin and default to a read-only token bound to one pre-authorized immutable snapshot in [widget_sessions.py](apps/api/app/services/widget_sessions.py#L21) and [v1.py](apps/api/app/routers/v1.py#L319). Token decoding enforces an exact scope set for `snapshot_read` or explicit `analysis_create` mode in [enterprise_auth.py](apps/api/app/core/enterprise_auth.py#L365), and snapshot reads enforce the exact claim in [v1.py](apps/api/app/routers/v1.py#L503). The widget refuses cross-origin token transmission and response-origin drift in [element.tsx](apps/widget/src/element.tsx#L238), tested end-to-end in [test_enterprise_v1.py](apps/api/tests/test_enterprise_v1.py#L324) and [session.test.ts](apps/widget/tests/session.test.ts#L86).
- **Impact:** A stolen or confused browser token could otherwise retrieve a different report or leak through redirects/origin drift.
- **Fix:** Added short-lived mode-specific scopes, default exact-snapshot read binding, exact-origin canonicalization, resource claims, server enforcement, memory-only token handling, and response-origin verification.
- **Mitigation:** Partners must mint sessions only from their backend and register the smallest production origin set.
- **False-positive note:** The host platform's own XSS remains outside this widget's trust boundary and requires the partner's CSP and application controls.

### SEC-005 — Fail-open deployment environment

- **Severity:** High
- **Status:** Fixed
- **Evidence:** The environment is a closed enum that defaults to production in [config.py](apps/api/app/core/config.py#L14). Staging/production require auth, PostgreSQL, SSO, keys, S3/KMS, scanning, Redis, and disabled legacy/docs through [config.py](apps/api/app/core/config.py#L278). Startup and workers enforce readiness in [main.py](apps/api/app/main.py#L30) and [worker.py](apps/api/scripts/worker.py#L38); `/ready` also probes live dependencies in [main.py](apps/api/app/main.py#L99).
- **Impact:** A misspelled or missing environment value could otherwise enable anonymous/legacy behavior or local insecure storage in a deployed system.
- **Fix:** Added fail-closed defaults, strict environment validation, static control checks, live readiness probes, and startup refusal.
- **Mitigation:** Deployment automation must treat readiness failure as no-go and keep secrets out of image layers.
- **False-positive note:** Development remains available only through explicit `ENVIRONMENT=development` configuration.

### SEC-006 — OIDC JWKS SSRF and recyclable-email identity

- **Severity:** High
- **Status:** Fixed
- **Evidence:** OIDC URLs require canonical HTTPS and an exact host allowlist in [config.py](apps/api/app/core/config.py#L102). JWKS fetching disables redirects and ambient proxies and caps time/body size in [enterprise_auth.py](apps/api/app/core/enterprise_auth.py#L239). Users bind to issuer/subject, require verified email, and intersect asserted scopes with local RBAC in [enterprise_auth.py](apps/api/app/core/enterprise_auth.py#L318). Binding is an explicit operator action in [bind_oidc_user.py](apps/api/scripts/bind_oidc_user.py#L29), tested in [test_enterprise_v1.py](apps/api/tests/test_enterprise_v1.py#L531).
- **Impact:** An attacker could otherwise target internal URLs through JWKS configuration or inherit access when an email address is recycled.
- **Fix:** Added strict URL validation, bounded fetch behavior, algorithm/issuer/audience/time checks, issuer-subject binding, `email_verified`, local active-user lookup, and RBAC intersection.
- **Mitigation:** Restrict egress to the approved IdP, monitor key rotation, and recertify local bindings.
- **False-positive note:** A compromised approved identity provider remains a platform trust dependency, not an SSRF bypass in this code.

### SEC-013 — Vulnerable dependency baseline

- **Severity:** High
- **Status:** Fixed
- **Evidence:** Patched versions are pinned in [requirements.txt](apps/api/requirements.txt#L1); repeatable Python and npm audit gates are part of [verify.sh](scripts/verify.sh#L18) and CI. The final local audits reported no known vulnerabilities.
- **Impact:** Previously pinned framework, multipart, PDF, and test packages included published advisories.
- **Fix:** Upgraded the affected packages, kept exact pins/lockfiles, added `pip-audit`, `pip check`, and high-severity npm audit gates.
- **Mitigation:** Run advisory scans on every change and on a schedule; a clean scan is time-bound, not a guarantee of no latent vulnerability.
- **False-positive note:** Findings were based on package/version advisories, not proof that every advisory path was exploitable in TenderAI.

## Medium

### SEC-007 — Linear API-key authentication scan

- **Severity:** Medium
- **Status:** Fixed
- **Evidence:** Partner keys use a globally unique indexed public prefix in [enterprise.py](apps/api/app/models/enterprise.py#L20). Authentication selects at most eight matching active accounts before constant-time digest verification in [enterprise_auth.py](apps/api/app/core/enterprise_auth.py#L176); provisioning regenerates prefix collisions in [provision_partner.py](apps/api/scripts/provision_partner.py#L55).
- **Impact:** Invalid unauthenticated requests could otherwise force an O(N) scan and HMAC work across every partner account.
- **Fix:** Added indexed candidate selection, a strict bound, collision-safe provisioning, and a unique migration constraint.
- **Mitigation:** Keep edge and Redis rate limits enabled and alert on authentication failures.
- **False-positive note:** The key prefix is intentionally public selection material; only the full random key is secret.

### SEC-008 — Untrusted parsers execute in the API process

- **Severity:** Medium
- **Status:** Partially mitigated; open production hardening gate
- **Evidence:** Upload size is bounded and parsing/storage work is moved off the event loop behind a four-slot semaphore in [v1.py](apps/api/app/routers/v1.py#L536) and [v1.py](apps/api/app/routers/v1.py#L614). Files are validated, scanned, quarantined, integrity-hashed, and authenticated-encrypted by [secure_storage.py](apps/api/app/services/secure_storage.py#L464) and [enterprise_storage.py](apps/api/app/services/enterprise_storage.py#L209).
- **Impact:** A malicious or pathological PDF/DOCX/XLSX/image may still exploit a parser defect or exhaust CPU/memory in the API container.
- **Fix:** Removed blocking work from the event loop, bounded concurrent jobs and input sizes, and made scanner/encryption controls fail closed in deployed environments.
- **Mitigation:** Before broad untrusted production, run extraction in an isolated non-root worker/container with CPU, memory, time, file, process, filesystem, and network limits; kill and quarantine on timeout/crash.
- **False-positive note:** Malware scanning does not make complex document parsers memory-safe and is not a replacement for process isolation.

### SEC-009 — Outbox crash recovery and stale-worker overwrite

- **Severity:** Medium
- **Status:** Fixed
- **Evidence:** Claims use expiring lease tokens and reclaim stale processing records in [webhook_outbox.py](apps/api/app/services/webhook_outbox.py#L231); terminal updates compare the current lease token in [webhook_outbox.py](apps/api/app/services/webhook_outbox.py#L540). Crash and stale-owner behavior is tested in [test_webhook_registry_outbox.py](apps/api/tests/test_webhook_registry_outbox.py#L745) and [test_webhook_registry_outbox.py](apps/api/tests/test_webhook_registry_outbox.py#L800).
- **Impact:** A worker crash could strand events forever, while an old worker could overwrite a newer delivery attempt.
- **Fix:** Added stale lease recovery, opaque per-claim tokens, compare-and-set outcome recording, retry bounds, and fixed non-sensitive errors.
- **Mitigation:** Alert on old `processing`, retry exhaustion, and lease-loss counters; receivers must remain idempotent.
- **False-positive note:** At-least-once delivery can still produce a duplicate after a network ambiguity; that is expected and handled by receiver deduplication.

### SEC-010 — Unbounded webhook registration/fan-out

- **Severity:** Medium
- **Status:** Fixed
- **Evidence:** Registration serializes duplicate/quota checks and validates partner ownership in [webhook_registry.py](apps/api/app/services/webhook_registry.py#L235). Delivery selects only `max_fanout + 1` and fails closed above the bound in [webhook_outbox.py](apps/api/app/services/webhook_outbox.py#L431), tested in [test_webhook_registry_outbox.py](apps/api/tests/test_webhook_registry_outbox.py#L858).
- **Impact:** Endpoint proliferation could amplify one event into excessive outbound traffic, cost, and database work.
- **Fix:** Added active endpoint quotas, duplicate rejection, bounded pagination/fan-out, and terminal failure before network delivery.
- **Mitigation:** Keep contractual endpoint limits below infrastructure capacity and meter delivered fan-out.
- **False-positive note:** Intentional bounded delivery to multiple registered endpoints remains supported.

### SEC-011 — Audit/snapshot evidence not independently anchored

- **Severity:** Medium
- **Status:** Mitigated; external anchoring remains a release gate
- **Evidence:** Audit events use HMAC-SHA256 with key IDs and a retired verification ring in [persistent_audit.py](apps/api/app/services/persistent_audit.py#L56) and reject an unkeyed downgrade in [persistent_audit.py](apps/api/app/services/persistent_audit.py#L133). Snapshot v2 hashes ownership, references, actor, timestamp, model/prompt, input/output, and prior hash in [analysis_snapshots.py](apps/api/app/services/analysis_snapshots.py#L104). Database update/delete triggers are restored by [20260710_0004_identity_ownership_integrity.py](apps/api/alembic/versions/20260710_0004_identity_ownership_integrity.py#L20).
- **Impact:** Hash-only rows could be rewritten by a database attacker; even keyed rows can be rewritten or wholly deleted by an attacker who also controls runtime keys and the database.
- **Fix:** Added keyed versioned integrity, rotation verification, richer immutable snapshot material, constant-time comparison, append-only triggers, and chain verification endpoints.
- **Mitigation:** Periodically sign/checkpoint chain heads to independently administered immutable/WORM storage or a transparency service, and test restore/reconciliation with separated key custody.
- **False-positive note:** “Immutable” here means application/database append-only plus tamper evidence; it does not yet mean regulator-certified WORM retention.

### SEC-012 — Webhook receiver replay deduplication

- **Severity:** Medium
- **Status:** Shared integration requirement; must pass each partner acceptance test
- **Evidence:** Outbound envelopes have stable event IDs and timestamps and are signed with a replay-bounded HMAC contract in [webhook_delivery.py](apps/api/app/services/webhook_delivery.py#L407). The receiver requirement is documented in [partner-integration-guide.md](docs/partner-integration-guide.md#L110).
- **Impact:** A receiver that verifies only the signature but does not atomically store event IDs can repeat billing, task, notification, or workflow side effects.
- **Fix:** Sender-side IDs, timestamps, signatures, retry policy, and deduplicated durable outbox are implemented.
- **Mitigation:** Every buyer receiver must verify against the raw body, reject stale timestamps, atomically insert the event ID before side effects, and return success for an already-processed ID.
- **False-positive note:** TenderAI cannot enforce transaction semantics inside a buyer-controlled receiver, so this is not closable solely in the sender repository.

## Low

No additional low-severity findings require release action. Standard defense-in-depth work—CSP tuning at each host, key rotation drills, external log retention, accessibility/browser QA, and privacy/legal controls—remains in the release checklist.

## Release recommendation

Approve only a restricted, named-tenant pilot with mandatory human review until SEC-008 isolation, SEC-011 independent checkpoints, receiver replay tests, the 200–500 human-reviewed document benchmark, and production restore/incident evidence are complete. Do not represent this report as penetration-test, SOC 2, ISO 27001, or production-certification evidence.
