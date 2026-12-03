# TenderAI enterprise architecture

TenderAI is an OEM bid-readiness service for existing tender-listing platforms. The host platform remains responsible for discovery, customer identity, checkout, and final submission. TenderAI accepts source documents and bidder evidence, produces cited readiness decisions, and persists the review workflow and outcome measurements.

This document describes the industry release candidate. It is an implementation map, not a certification or a claim that a buyer pilot has passed.

## System context

```text
Partner portal / bid desk
  |  OIDC user token or tenant-bound service API key
  |  short-lived, origin-bound browser session only for the widget
  v
TenderAI API (/api/v1)
  |-- identity, RBAC, tenant scope, distributed rate limit
  |-- document intelligence and immutable readiness snapshots
  |-- company vault and bid-workspace workflow
  |-- usage, billing, outcomes, audit chain, webhook registry
  |
  +--> PostgreSQL ........ system of record and transactional outbox
  +--> encrypted S3/KMS .. source documents and generated annexures
  +--> ClamAV ............ fail-closed upload scanning
  +--> Redis ............. cross-replica rate-limit state
  +--> OIDC/JWKS ......... human SSO verification
  +--> Worker ............ reminders, expiries, review SLAs, webhooks
                             |
                             +--> allowlisted HTTPS partner endpoints
```

The React/Web Component widget renders a minimized readiness projection. It never receives a partner service API key, stores a bidder document, submits a bid, or decides whether a host-platform user may purchase or open a workflow.

## Runtime components

| Component | Responsibility | State |
| --- | --- | --- |
| `apps/api` | Versioned API, authentication, authorization, extraction, workflow, reporting | Stateless process; PostgreSQL/object store hold durable state |
| `apps/api/scripts/worker.py` | Document-expiry scans, due reminders, overdue review alerts, outbox delivery | Uses PostgreSQL claims and idempotent event identities |
| PostgreSQL | Tenants, partners, users, objects, analyses, snapshots, workspaces, usage, outcomes, outbox, audit | Authoritative transactional store |
| S3 with KMS | Encrypted object bytes for production | Metadata and content hash remain in PostgreSQL |
| ClamAV | Upload malware verdict before release | Scanner errors quarantine files in production |
| Redis | Distributed request quotas | Not a business-data source of truth |
| `apps/widget` | White-label React component and Shadow DOM Web Component | No persistent credentials; browser state only |
| `apps/web` | TenderAI-operated bid-desk UI | Uses an in-memory access token; no bundled admin key |

## Document-intelligence boundary

The engine detects formats from content and supports PDF, DOCX, XLSX, CSV/TSV, HTML, text, and bounded ZIP packages. Native PDF text is preferred; low-text PDF pages use Tesseract OCR when available. PDF tables, spreadsheet sheets/rows, DOCX tables/paragraphs, and delimited rows retain source locators.

Each extracted requirement includes source text, extraction method, confidence, and a locator such as an exact PDF page, spreadsheet sheet/row, table, or paragraph. DOCX page locations are explicitly approximate because pagination depends on the rendering application. Low-confidence or informational conclusions require human review.

Document parsing has limits on bytes, archive expansion, compression ratio, nesting, pages, text, tables, cells, clauses, and OCR duration. Archive traversal, encrypted archives, ambiguous members, and format mismatches fail closed.

The benchmark contract and annotation protocol are in [benchmark-annotation-guide.md](benchmark-annotation-guide.md).

## Identity and tenancy

Every production `/api/v1` request must resolve to one `RequestPrincipal` with a database tenant ID, subject, roles, and scopes.

- Human access uses an asymmetric OIDC token validated against allowlisted HTTPS issuer/JWKS endpoints, audience, algorithm, timestamps, and required claims. The verified email must match an active local user already bound to the immutable `(issuer, subject)` pair.
- The local user role is authoritative. If the IdP supplies roles, it must include that local role. If the IdP supplies scopes, effective scopes are the intersection of the role scopes and asserted scopes.
- Machine integrations use a tenant-bound partner API key. Only a peppered HMAC digest is stored; the raw key is returned once during provisioning.
- Browser widget sessions use a separate short-lived HS256 key and are bound to tenant, partner, exact origin, tender reference, company reference, and narrow scopes.
- Route queries include the authenticated tenant. A tenant identifier supplied by a caller is not used to select another tenant's data.

The **tenant is the contractual and legal data-isolation boundary**. Partner accounts inside one tenant are scoped service credentials for the same buyer: partner-produced snapshots, analyses, workspaces, usage, outcomes, and webhooks are account-owned, while the buyer's company master/vault is tenant-shared by design and protected by document scopes. A listing platform must use separate tenants for customers requiring independent legal isolation; do not model unrelated customers as partner accounts in one tenant without first adding an explicit sub-tenant/company-grant layer.

Default roles are `admin`, `analyst`, `reviewer`, and `viewer`. The exact scope matrix is maintained in `app/core/enterprise_auth.py` and summarized in the deployment runbook.

## Storage and integrity

Uploads are assigned opaque object IDs and validated by bytes, declared media type, extension, size, and safe archive structure. Production requires a malware scanner and application-layer AES-256-GCM encryption. The S3 adapter additionally requests SSE-KMS and records the KMS key ID. A SHA-256 content digest is stored with the object metadata.

Readiness snapshots include all persisted identity/reference metadata in their versioned per-tenant SHA-256 chain. Production audit events use a per-tenant HMAC-SHA-256 chain whose key is held outside the database; database triggers reject updates and deletes to both tables. This detects database-only chain rewrites and blocks ordinary mutation paths, but independent WORM checkpoints remain recommended for regulated records.

## Asynchronous delivery

Business mutations enqueue transactional outbox events in PostgreSQL. The worker claims bounded batches, commits the claim before network I/O, delivers matching events to active tenant endpoints, and records delivered, retryable, or terminal outcomes.

Webhook targets must be exact allowlisted HTTPS hosts on port 443. Delivery rejects credentials, redirects, private/reserved addresses, DNS drift, oversized payloads/responses, and proxy-environment inheritance. The immutable body is signed with HMAC and the event ID and timestamp; retries reuse the same event identity.

## Versioning and compatibility

- New enterprise integrations use `/api/v1`.
- The legacy `/api` surface is disabled by default in production and should remain disabled for new buyers.
- Readiness snapshots carry model version, prompt version, input/output hashes, and event hash.
- Webhook envelopes carry a stable event ID, event type, creation time, and data object.
- The widget accepts the immutable v1 snapshot envelope and direct snapshot projection in addition to its native result type.

Breaking API, event, or widget changes require a new major contract or an explicitly versioned payload. Do not silently reinterpret stored outcomes, benchmark annotations, workflow states, or billing meters.

## Deliberate exclusions

TenderAI does not bypass CAPTCHA, OTP, DSC, login walls, or procurement-site access controls. It does not auto-submit a bid. It does not turn an extraction confidence score into legal or financial advice. The final filing, evidence approval, and official-portal action remain human-controlled.
