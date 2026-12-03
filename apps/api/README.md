# TenderAI API

FastAPI service for tenant-scoped tender document intelligence, immutable bid readiness, company evidence, bid-workspace automation, signed webhooks, usage billing, outcomes, and audit chains.

The enterprise contract is `/api/v1`. Older `/api` tender-ingestion/report routes remain available for local migration compatibility and are disabled by default in production.

## Local run

```bash
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Development defaults to SQLite, creates a local schema, and seeds prototype data. Do not use development identity fallback, SQLite, runtime DDL, or seed data in production.

Checks:

```bash
python -m pytest
alembic -c alembic.ini check
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/ready
```

## Enterprise v1 surface

- Identity and widget sessions: `/api/v1/identity`, `/api/v1/widget/sessions`
- Cited document intelligence: `/api/v1/documents/analyze`, `/api/v1/documents/analyses/{id}`
- Company vault: `/api/v1/companies/{id}/documents`
- Immutable readiness: `/api/v1/analyses/readiness`, `/api/v1/snapshots/{id}`
- Chain verification: `/api/v1/snapshots/chain/verify`, `/api/v1/audit/chain/verify`
- Bid workspaces: `/api/v1/workspaces` and nested tasks, comments, approvals, reminders, reviews, and annexure rendering
- Webhooks: `/api/v1/webhooks`
- Usage and billing: `/api/v1/usage`, `/api/v1/billing/quote`
- Outcomes and pilot scorecard: `/api/v1/outcomes`, `/api/v1/outcomes/scorecard`
- Reviewed benchmark: `/api/v1/benchmarks/latest`

All v1 routes use tenant-bound authentication and distributed per-subject quotas. Machine calls send a database-backed partner `X-API-Key`; human calls send an OIDC bearer token. The browser widget receives only a short-lived, origin/tender/company-bound session minted by a partner backend.

`POST /api/v1/analyses/readiness` requires `Idempotency-Key` and persists an immutable input/output snapshot. Analyze source files through `/api/v1/documents/analyze`, then pass up to 20 returned IDs as `document_analysis_ids`. The frozen `enterprise_evidence` overlay carries exact thresholds and page/sheet/row/table citations into the widget. Omitting IDs returns an explicit `metadata_only` and review-required grade.

## Partner provisioning

The tenant must already exist. Generate a least-privilege service identity:

```bash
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
  --plan growth
```

The raw API key is printed once. TenderAI retains only its peppered HMAC digest.
When any `--scope` flag is present, repeat it for every required permission; explicit scopes replace role-derived defaults.

## Migrations and workers

Production schema changes use Alembic; production startup does not create or seed tables:

```bash
alembic -c alembic.ini current
alembic -c alembic.ini upgrade head
alembic -c alembic.ini check
```

Run one migration job before rolling API replicas, then start the automation/outbox worker:

```bash
python scripts/worker.py --interval-seconds 15 --batch-size 100
```

The worker emits expiry, reminder, and review-SLA events and delivers signed webhook outbox rows. Use `--once` for a bounded diagnostic cycle.

Run a real reviewed benchmark with:

```bash
python scripts/run_intelligence_benchmark.py \
  /secure/benchmark/manifest.json \
  --document-root /secure/benchmark/documents \
  --dataset-name buyer-a-acceptance-v1 \
  --tenant-slug buyer-a-benchmark \
  --created-by release-approver \
  --include-case-results \
  --require-gate
```

Never substitute unit fixtures for the required 200–500 human-reviewed tender evidence.

## Production controls

`ENVIRONMENT=production` requires PostgreSQL, strict hosts/HTTPS origins, disabled docs and legacy API, allowlisted HTTPS OIDC endpoints, independent identity/widget/storage/webhook/audit keys, S3/KMS, ClamAV, and Redis configuration. Bind each local user to an immutable issuer/subject with `python scripts/bind_oidc_user.py`; email alone is not an identity binding. The service refuses startup when deterministic configuration checks fail.

`/ready` checks PostgreSQL plus live Redis, ClamAV, and S3 availability and returns HTTP 503 when a required control or dependency fails. Deployment automation must additionally probe ClamAV signature freshness, OIDC login/JWKS, KMS encrypt/decrypt, and allowed webhook egress.

See:

- [Architecture](../../docs/architecture.md)
- [Enterprise deployment and operations](../../docs/enterprise-deployment-runbook.md)
- [Partner integration](../../docs/partner-integration-guide.md)
- [Benchmark annotation and acceptance](../../docs/benchmark-annotation-guide.md)
- [Release readiness](../../docs/release-readiness-checklist.md)

TenderAI never bypasses CAPTCHA, OTP, DSC, login walls, or official procurement controls, and it never auto-submits a bid.
