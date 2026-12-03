# Enterprise deployment and operations runbook

This runbook is for a single-region TenderAI industry release-candidate deployment. Replace example domains and identifiers. The checked-in Docker Compose file is a development topology with development keys and must not be used as a production template.

## 1. Production prerequisites

Provision these services before deploying the application:

- managed PostgreSQL with encrypted storage, point-in-time recovery, private networking, TLS, and a dedicated least-privilege application role;
- a private S3 bucket with versioning, block-public-access, a customer-managed KMS key, lifecycle rules, and an application role limited to the tenant object prefix pattern;
- Redis reachable over a private TLS endpoint for distributed rate limits;
- ClamAV with current signature databases and a monitored `INSTREAM` listener;
- an OIDC provider exposing HTTPS JWKS, with issuer and audience dedicated to TenderAI;
- a secrets manager capable of versioning and audit logging;
- an HTTPS ingress/WAF that preserves the original host, strips untrusted forwarding headers, bounds request bodies, and applies denial-of-service controls;
- centralized logs, metrics, traces, alerting, and an on-call destination.

Use separate accounts/projects, databases, buckets, KMS keys, Redis namespaces, OIDC clients, and secrets for development, staging, and production. Do not copy bidder documents or production identity data into lower environments.

## 2. Required configuration

Start from `apps/api/.env.example`, but inject secrets from a secret manager instead of committing an `.env` file.

| Control | Production setting |
| --- | --- |
| Runtime | `ENVIRONMENT=production` |
| Database | PostgreSQL URL with TLS; never SQLite |
| Hosts | Exact public API hosts in `ALLOWED_HOSTS`; no wildcard |
| Browser origins | Exact HTTPS origins in `CORS_ORIGINS`; keep `CORS_ALLOW_CREDENTIALS=false` unless a reviewed cookie design requires otherwise |
| API exposure | `ENABLE_API_DOCS=false`, `ENABLE_LEGACY_API=false` |
| Partner identity | At least 32 random bytes in `IDENTITY_HMAC_PEPPER_B64` |
| Human identity | `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`, exact `OIDC_ALLOWED_HOSTS`, asymmetric `OIDC_ALGORITHMS` |
| Widget sessions | At least 32 random bytes in `WIDGET_SIGNING_KEY_B64` and stable issuer/audience values |
| Object store | `STORAGE_BACKEND=s3`, bucket, region, and KMS key ID |
| Object encryption | Exactly 32 random bytes in `STORAGE_ENCRYPTION_KEY_B64` and a non-secret version label in `STORAGE_ENCRYPTION_KEY_ID` |
| Upload scanning | `MALWARE_SCANNER=clamav` plus host, port, and timeout |
| Rate limiting | Private/TLS `REDIS_URL`; quota backend failures deny requests temporarily |
| Webhook secrets | Exactly 32 random bytes in `WEBHOOK_SECRET_KEY_B64` |
| Webhook egress | Exact partner domains in `WEBHOOK_ALLOWED_HOSTS`; only HTTPS port 443 is accepted |
| Audit integrity | `AUDIT_SIGNING_KEY_B64`, versioned `AUDIT_SIGNING_KEY_ID`, and retired-key `AUDIT_VERIFICATION_KEYS_JSON` |
| Proxy trust | Exact ingress proxy addresses in `FORWARDED_ALLOW_IPS`; never trust every source |

Generate independent keys for every purpose and environment. A convenient local command is `openssl rand -base64 32`; production generation and custody must occur in the approved secrets manager/KMS workflow.

`ENVIRONMENT=staging` and `ENVIRONMENT=production` fail closed; unknown environment names are rejected and an omitted value defaults to production. Startup validates safe configuration. `/ready` then probes PostgreSQL, Redis, ClamAV, and S3; deployment automation separately tests KMS encrypt/decrypt, ClamAV signature freshness, OIDC login/JWKS, DNS, and webhook egress.

## 3. Build and release

Build one immutable API image and promote the same digest through environments:

```bash
docker build --pull --tag registry.example/tenderai-api:<release> apps/api
docker push registry.example/tenderai-api:<release>
```

Record the source commit, image digest, migration head, dependency scan result, API/widget build results, benchmark dataset fingerprint, and approvals in the release record. Sign the image and produce an SBOM in the deployment platform; these supply-chain operations are not implemented by this repository.

Before production promotion, require:

```bash
cd apps/api
python3.12 -m pytest
alembic -c alembic.ini check

cd ../widget
npm ci
npm test
npm run build
npm audit --audit-level=high

cd ../web
npm ci
npm run build
npm audit --audit-level=high
```

A green test/build run is necessary but does not replace the reviewed benchmark, penetration test, restore rehearsal, or buyer acceptance.

## 4. Database migrations

Production startup never creates tables or seed data at runtime. Alembic owns schema changes.

1. Take or verify a recoverable PostgreSQL backup and note the recovery point.
2. Put destructive or long-running schema changes through a staging rehearsal against a production-sized clone.
3. Stop writes when a migration is not backward compatible. Prefer expand/migrate/contract changes across separate releases.
4. Run a single migration job before rolling API and worker replicas:

```bash
cd /app
alembic -c alembic.ini current
alembic -c alembic.ini upgrade head
alembic -c alembic.ini current
alembic -c alembic.ini check
```

5. Start the API rollout only after the migration job succeeds. The image entrypoint also runs `upgrade head`; serialize first startup so no replica races to apply a new migration.
6. Start workers after the API schema is at the expected head.

Do not run an Alembic downgrade in production merely to roll back application code. Restore a compatible application release when possible. Use `alembic downgrade` only after its data-loss impact has been reviewed and rehearsed; otherwise restore the database and object store to the recorded recovery point.

## 5. API and worker rollout

The default API entrypoint starts Uvicorn after migrations. Run at least two API replicas behind the ingress and a separately scalable worker process:

```bash
python scripts/worker.py --interval-seconds 15 --batch-size 100
```

The worker performs four bounded jobs per cycle:

- vault document expiry warnings and expiration state changes;
- scheduled reminder dispatch events;
- overdue human-review SLA events;
- signed transactional-outbox webhook delivery.

PostgreSQL row claims and deterministic identities make the jobs retryable. Multiple production workers require PostgreSQL; SQLite is only for local development. Keep worker clocks synchronized, terminate with `SIGTERM`, and allow an in-flight bounded cycle to finish.

For one-shot diagnosis, run:

```bash
python scripts/worker.py --once --batch-size 25
```

Worker output contains fixed status counters and error types. Alert on repeated `status=error`, growing pending/failed outbox rows, overdue reminders/reviews, or a stopped heartbeat. Never add document content, webhook bodies, tokens, signing secrets, or bidder PII to worker logs.

## 6. Health, readiness, and smoke tests

- `/healthz` is a process liveness check.
- `/ready` executes a database query, checks configuration controls, and live-probes Redis, ClamAV, and S3 with bounded timeouts and a short cache.
- A failed readiness check returns HTTP 503 and a boolean-only dependency map; no connection detail is exposed.
- OIDC login/JWKS, KMS encrypt/decrypt, ClamAV signature freshness, and webhook egress still require independent synthetics.

After a rollout, use a non-production synthetic tenant to verify:

1. OIDC login and `GET /api/v1/identity` return the expected tenant, role, and scopes.
2. A provisioned service key can call its authorized endpoint and receives rate-limit headers.
3. A clean fixture uploads, is scanned/encrypted, analyzes, and downloads with the same SHA-256 digest.
4. An EICAR test fixture is quarantined in an isolated security test; never run this against a buyer tenant without approval.
5. A readiness call with an `Idempotency-Key` replays the same immutable snapshot on retry.
6. Snapshot and audit verification endpoints report intact tenant chains.
7. A test workspace creates a task, approval, review, reminder, and annexure export.
8. A canary webhook receives one signed event and rejects a modified signature.
9. Usage, billing quote, outcome event, and pilot scorecard remain tenant-scoped.

Abort or roll back the application rollout if tenant resolution, authorization, object integrity, migration state, scanning, encryption, chain verification, or webhook signing fails.

## 7. SSO and RBAC operations

OIDC tokens must contain standard `iss`, `aud`, `exp`, `iat`, `sub`, `email`, and `email_verified=true` claims plus the configured tenant claim (default `tenant_slug`). Roles and scopes use the configured claim names (defaults `roles` and `scope`). Only configured asymmetric algorithms and exact allowlisted HTTPS issuer/JWKS hosts are accepted.

An active local user with the same tenant and email must exist and be bound to the immutable `(issuer, subject)` pair with `python scripts/bind_oidc_user.py`. The local role is the maximum authority:

| Role | Effective default scopes |
| --- | --- |
| `viewer` | Read analyses, documents, snapshots, and workspaces |
| `reviewer` | Viewer access plus `reviews.write` |
| `analyst` | Read/write analyses, documents, workspaces, and reviews; read snapshots; write outcomes |
| `admin` | Every known v1 scope, including audit, benchmark, webhook, usage, billing, outcome, and widget-session administration |

An IdP scope claim can only reduce these defaults. A review resolution additionally requires `admin` or `reviewer`. Partner service accounts receive explicit roles/scopes and quotas during provisioning; do not give a listing-page integration `admin` merely for convenience.

Provision a partner only after its tenant exists:

```bash
cd apps/api
python scripts/provision_partner.py \
  --tenant-slug buyer-a \
  --name "Buyer A production" \
  --slug buyer-a-prod \
  --role analyst \
  --scope analyses.read \
  --scope analyses.write \
  --scope snapshots.read \
  --scope widget.sessions.write \
  --origin https://portal.buyer-a.example \
  --plan growth \
  --requests-per-minute 300 \
  --monthly-analysis-limit 10000
```

The command prints the raw API key once. Transfer it through the buyer's approved secret channel, store only its prefix in support records, and require rotation after suspected exposure. Deactivation is performed by setting the partner account status to disabled through an approved operator procedure; the release candidate does not yet expose a public credential-management endpoint.

When any `--scope` is supplied, the script uses the explicit scope list instead of deriving all defaults from `--role`; repeat `--scope` for every required permission. Review the returned account in the database/operator record before sharing the key.

Quarterly, review active local users, partner accounts, roles, scopes, allowed origins, quotas, last use, and buyer ownership. Disable dormant or ownerless identities.

## 8. Key rotation

The release candidate loads one active key for partner-key HMAC, widget signing, application object encryption, webhook-secret encryption, and audit signing. Audit verification supports a bounded retired-key ring; the other encrypted/signing surfaces do not yet provide automated multi-key rotation. A blind environment-variable change can invalidate credentials or make existing ciphertext unreadable.

Use a coordinated maintenance change:

| Key | Safe rotation procedure |
| --- | --- |
| Partner HMAC pepper | With an approved offline procedure, pre-stage replacement accounts/digests calculated with the new pepper and distribute the new raw keys. During a planned cutover, switch the global pepper and have buyers confirm the new keys; all old-pepper keys stop working at that moment. Retain the old pepper only for the rollback window, then disable old accounts. Existing digests cannot be converted without raw keys, and zero-downtime overlap requires dual-pepper code not present in this release. |
| Widget signing key | Reduce token TTL, stop minting with the old key, wait for the maximum one-hour token lifetime plus clock skew, deploy the new key, and mint fresh sessions. Coordinate downtime unless dual-key verification is added. |
| Application object key | Inventory objects by `encryption_key_id`, retain the old key, decrypt and re-encrypt every object under controlled tooling, verify plaintext SHA-256, update metadata transactionally, then retire the old key. No bulk rotation command ships today. |
| S3 KMS key | Keep old KMS decrypt permission during re-encryption. Use the cloud provider's audited copy/re-encrypt operation, verify versions, then remove the old grant after the recovery window. |
| Webhook-secret key | Decrypt every stored endpoint secret with the old key and re-encrypt with the new key in an audited offline migration. Verify a canary delivery before retiring the old key. No bulk rotation command ships today. |
| Partner endpoint signing secret | Register a new endpoint/secret, let the receiver accept both secrets for an overlap window, verify delivery, then disable the old endpoint. The creation response reveals a signing secret once. |
| Audit signing key | Add the old key to `AUDIT_VERIFICATION_KEYS_JSON`, deploy the new `AUDIT_SIGNING_KEY_B64` and unique `AUDIT_SIGNING_KEY_ID`, append a canary event, and verify the complete chain. Retain each retired verification key for at least the longest audit-event retention period. |

Back up required old key versions before rotation, under split custody and with an expiry date. Never place raw keys in logs, tickets, shell history, database dumps, or benchmark manifests.

## 9. Backup and restore

### Backup policy

- Enable PostgreSQL continuous archiving/PITR and daily encrypted logical or physical backups. Keep a separately protected copy according to the buyer retention contract.
- Enable S3 versioning and, where the contract requires it, Object Lock in compliance/governance mode. Replicate to a separate failure domain.
- Back up secret versions and KMS recovery material using the cloud provider's supported controls. Database and object backups are unusable without the matching keys.
- Treat Redis as rebuildable rate-limit state. Do not depend on it to recover business records.
- Export release metadata: image digest, Alembic head, configuration version, dataset fingerprint, and external audit-chain checkpoints.

### Restore procedure

1. Declare the recovery point and stop all API/worker writes.
2. Restore secrets/KMS access first, without exposing key material to operators.
3. Restore PostgreSQL and the S3 bucket to a mutually consistent point. A database row without its referenced object version is an incomplete restore.
4. Deploy the application image compatible with the restored Alembic revision; migrate forward only after validation.
5. Check database counts and foreign keys, sample object reads and SHA-256 hashes, and scan status metadata.
6. Verify every tenant's snapshot and audit chains through the v1 verification endpoints. Compare external checkpoints if maintained.
7. Keep webhook delivery paused until duplicate-event risk is assessed. Receivers must deduplicate by event ID.
8. Run synthetic smoke tests, document the RPO/RTO achieved, obtain incident/recovery approval, then resume workers and API writes.

Rehearse a full restore at least quarterly and after material schema, storage, or key-management changes. A backup that has not been restored is not release evidence.

## 10. Data retention and deletion

The database contains a `retention_until` field for stored objects, but this release does not include a general purge/legal-hold worker. Retention therefore requires an approved operational process; do not advertise automated deletion until it exists and is tested.

Agree a tenant-specific schedule with the buyer's legal and security teams. A starting policy for review, not legal advice, is:

| Data class | Candidate retention rule |
| --- | --- |
| Uploaded bidder evidence and generated annexures | Active contract/workspace plus 90 days, unless a bid dispute or legal hold applies |
| Readiness snapshots and approval/audit records | Contractual procurement-record period; commonly longer than source-document convenience copies |
| Outcome and usage events | Billing/audit period required by contract and finance policy, pseudonymized where possible |
| Webhook payloads/outbox rows | Short operational window after terminal delivery, except incident evidence |
| Security/application logs | 30–90 days online plus approved archive period, with secrets and document content excluded |
| Benchmark source documents | Only while licensed/consented for evaluation; use a segregated, access-controlled corpus |

Deletion must verify tenant, legal-hold status, object/database references, backup lifecycle, and audit approval. Immutable snapshot/audit rows cannot be casually edited or deleted; contractual erasure requirements must be designed before onboarding the tenant. Report backup expiry separately from live deletion.

## 11. Incident response

Use the organization's incident process; the following is TenderAI-specific triage.

| Severity | Example | Initial response target |
| --- | --- | --- |
| SEV-1 | Suspected cross-tenant access, active key exfiltration, destructive data loss, widespread malicious upload release | Page immediately; contain within 15 minutes |
| SEV-2 | SSO bypass suspicion, chain-integrity failure, sustained API outage, webhook SSRF concern, major extraction corruption | Page within 15 minutes; contain within 60 minutes |
| SEV-3 | Single-tenant degradation, delayed worker, recoverable integration failure | Respond in business/on-call window defined by contract |

For every incident:

1. Preserve request IDs, image/config versions, identity subject hashes, audit/snapshot chain results, database timestamps, object hashes, scanner verdicts, and outbox event IDs. Do not copy raw bidder documents into chat or tickets.
2. Contain narrowly: disable the affected partner account or webhook, revoke an OIDC session/client, pause workers, block an ingress origin, or quarantine an object. Avoid deleting evidence.
3. For suspected tenant escape, stop affected write paths, preserve database/object snapshots, compare tenant predicates and access logs, and notify the security/privacy owner.
4. For a leaked service credential, disable it, provision a replacement, inspect usage and rate-limit records, and rotate dependent secrets only using the coordinated procedures above.
5. For malware/scanner failure, fail uploads closed, isolate affected objects, update signatures, rescan, and verify no quarantined object was released.
6. For extraction-quality regression, halt automatic customer-facing conclusions, route to human review, pin the last accepted engine, and rerun the frozen benchmark.
7. For webhook compromise, disable the endpoint, preserve signed event IDs/timestamps, rotate the endpoint secret with an overlap, and have the receiver reject replays.
8. Communicate according to buyer contract and applicable law. Record facts, scope, affected tenants, recovery, and follow-up controls without making unverified claims.

Complete a blameless review with root cause, detection gap, timeline, customer impact, corrective owners/dates, and a regression test or operational control.

## 12. Candidate SLOs and alerts

These are launch objectives to validate during a pilot, not measured historical achievements.

| Service indicator | Candidate objective | Measurement notes |
| --- | --- | --- |
| Authenticated v1 API availability | 99.9% monthly | Exclude agreed maintenance; include dependency failures |
| Non-extraction API latency | p95 under 500 ms | Measure at ingress by route and tenant plan |
| Document extraction latency | p95 under 15 seconds for the frozen benchmark limits | Matches the code gate; publish file-size/format distribution |
| Worker freshness | 99% of scheduled cycles start within 60 seconds | Alert after two missed cycles |
| Webhook delivery | 99% of accepted events reach an active healthy endpoint within 5 minutes | Exclude receiver outages only if contract says so; deduplicate by event ID |
| Data durability | RPO at most 15 minutes; RTO at most 4 hours | Accept only after a timed restore rehearsal |
| Critical authorization defects | Zero | Any confirmed tenant escape consumes the full error budget and triggers launch review |

Alert on elevated 5xx/429 rates, authentication failures, Redis fail-closed decisions, database saturation, ClamAV errors/signature age, S3/KMS errors, extraction failures/OCR timeouts, chain-verification failures, pending/failed outbox depth, overdue reviews, and backup/restore failures.

When the monthly error budget is exhausted, pause feature releases that increase risk and prioritize reliability/security remediation. Publish achieved SLOs with sample windows and exclusions; never present candidate objectives as observed results.
