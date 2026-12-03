# Partner widget, API, and webhook integration

This guide is for a tender-listing platform embedding TenderAI. Integrate and contract-test in a sandbox tenant first. Use a separate production tenant, service credential, allowed origins, webhook endpoint, and signing secret.

## Responsibility boundary

The partner owns user authentication, tender discovery, customer consent, checkout, entitlement, and official-portal submission. TenderAI owns tenant-scoped document analysis, readiness snapshots, bid-workspace automation, metering, and signed events.

A TenderAI tenant is the contractual data boundary. Multiple partner accounts in one tenant are credentials for the same buyer and share that tenant's company master/vault; generated analyses, snapshots, workspaces, usage, outcomes, and endpoints remain partner-account scoped. Provision separate tenants for unrelated bidder customers that require legal/data isolation. A buyer that needs many isolated customers behind one credential requires a reviewed sub-tenant/company-grant extension before launch.

The partner must never send its TenderAI service API key to a browser. The widget receives either a minimized report from the partner's backend-for-frontend (BFF) or a short-lived TenderAI widget session minted by that backend.

## Sandbox onboarding

1. Create a sandbox tenant and named owner contacts.
2. Agree the API base URL, `/api/v1` contract, partner plan, quotas, data region, retention, support path, and allowed tender sources.
3. Provision a least-privilege partner account with exact HTTPS page origins. Save the one-time raw API key in the sandbox secret manager.
4. Configure exact sandbox API hosts/CORS origins and webhook egress hosts. CORS is browser policy, not authorization.
5. Exchange a pseudonymous fixture tender, bidder profile, native PDF, scanned PDF, DOCX, and XLSX. Never use production bidder data in sandbox.
6. Validate identity, idempotent snapshots, tenant isolation, citations, low-confidence review, widget states, CTA ownership, signed webhooks, retries, billing meters, and deletion.
7. Freeze the contract tests and promote the same application/widget build by digest/version.

Production credentials are issued only after sandbox acceptance, security contacts, incident path, data-processing terms, and benchmark/pilot scope are approved.

## API authentication

Backend calls use:

```http
X-API-Key: <tenant-bound partner service credential>
```

Human bid-desk calls use an OIDC bearer token. Send an `X-Request-ID` for end-to-end support correlation. `/api/v1` responses expose rate-limit headers; retry `429` only after `Retry-After` and use jitter.

Use `GET /api/v1/identity` during integration to confirm the tenant, partner, authentication scheme, roles, and scopes. Never trust a tenant ID from a URL or browser field as authorization evidence.

`POST /api/v1/analyses/readiness` requires a printable 1–100 character `Idempotency-Key`. Reusing it with the same input replays the immutable snapshot; reusing it with different input is a conflict. Store the returned snapshot ID, request ID, hashes, model/prompt versions, and event hash.

For source-proven readiness, call `POST /api/v1/documents/analyze` for each tender file and pass the returned analysis IDs in `document_analysis_ids` when calling `/analyses/readiness`. TenderAI freezes the resulting exact thresholds and page/sheet/row/table locators into `enterprise_evidence`; the widget merges those cited clauses into its evidence ledger. Empty, incomplete, failed, uncited, approximate, and review-required evidence stays visibly distinct and fails closed. Never describe a `metadata_only` result as document-proven.

## Recommended widget flow: partner BFF

The BFF approach keeps TenderAI credentials and bidder authorization in the partner backend:

```text
browser widget -> partner opaque report URL -> partner authorization
               -> minimized readiness projection -> widget
```

1. The partner backend calls TenderAI, associates the snapshot with its authenticated customer, and stores only the required identifiers/projection.
2. The page renders `<tender-ai-readiness data-url="https://portal.partner.example/...">` with an opaque report ID.
3. The same-origin BFF verifies the current user may view that bidder/tender report and returns only widget fields, citations, and safe source links.
4. The widget fetch uses no credentials and rejects redirects, oversized responses, insecure non-local HTTP, and secret-like URL query parameters.
5. The host listens for widget events and performs its own entitlement/RBAC checks before opening checkout or a bid workflow.

Do not include raw bidder documents, API keys, bearer tokens, document numbers, personal data, or internal storage URLs in widget attributes, URLs, event details, analytics, or source links.

## Optional direct API flow: short-lived widget session

Use this only when the browser must fetch an immutable TenderAI snapshot directly.

1. The already-authenticated partner backend calls `POST /api/v1/widget/sessions` with its service key.
2. Supply a pseudonymous external user ID, the exact immutable `snapshot_id`, matching tender/company references, a registered exact HTTPS origin, locale, and a TTL of 60–3,600 seconds. Prefer 300 seconds. The default `snapshot_read` mode is read-only and bound to that one snapshot.
3. Return the session to the browser through an authenticated same-origin endpoint with `Cache-Control: no-store`.
4. Set `apiOrigin` and then the write-only `sessionToken` JavaScript properties before attaching the element. Do not use attributes, URLs, cookies, local/session storage, IndexedDB, telemetry, or server-rendered HTML.
5. Set `data-url` to the bound `/api/v1/snapshots/<id>` URL. The token, Origin header, tender reference, and company reference must match the minted session.
6. Clear the session on disconnect/navigation and mint another after expiry.

Widget sessions default to `snapshot_read` with only `snapshots.read`; the API verifies the snapshot belongs to the issuing partner and matches the declared tender/company before signing. A browser that must initiate a new readiness run can explicitly request `access_mode: "analysis_create"`, which omits `snapshot_id` and receives only `analyses.write`. The POST response contains the created snapshot; any later GET requires a newly minted exact-snapshot read token. Prefer creating the analysis in the partner backend and issuing an exact-snapshot read token.

The session API accepts `en`, `hi`, `gu`, and `mr` base locales. The widget ships reviewed built-in labels for English and Hindi; Gujarati or Marathi require the partner to register a complete reviewed locale bundle. Tender/source content remains in its source language.

Full installation, React/Web Component APIs, properties, events, themes, CSP nonce, localization, and security rules are in [the widget README](../apps/widget/README.md).

## Widget release controls

- Pin an exact package/build version and host the asset on an approved static origin. Do not load an unpinned “latest” build.
- Apply a strict CSP. Use the supported style nonce instead of adding broad `unsafe-inline` allowances.
- Test result, loading, empty, error, long-text, low-confidence, Hindi, keyboard, screen-reader, reduced-motion, and mobile states.
- Use only HTTPS logo/source/support URLs and review every theme for contrast and focus visibility.
- Treat `tenderai:primary-action`, citation, retry, ready, and error events as untrusted UI input. Re-authorize server-side.
- Keep the final bid submission human-controlled and display the immutable report version being approved.

## Webhook registration

Before registration, TenderAI operations must add the exact receiver hostname to `WEBHOOK_ALLOWED_HOSTS`. Wildcards, HTTP, non-443 ports, credentials, redirects, private/reserved IPs, and unstable DNS are rejected.

Register only required event types:

```http
POST /api/v1/webhooks
X-API-Key: <partner service credential>
Content-Type: application/json

{
  "target_url": "https://events.partner.example/tenderai/v1",
  "event_types": [
    "analysis.completed",
    "document.analyzed",
    "workspace.updated",
    "review.queued",
    "review.resolved",
    "outcome.recorded"
  ]
}
```

The response reveals the endpoint signing secret once. Store it in the receiver's secret manager. `GET /api/v1/webhooks` never returns it. `DELETE /api/v1/webhooks/<endpoint-id>` disables delivery without deleting the audit history.

Other emitted workflow/automation types include `workspace.created`, `task.created`, `task.updated`, `comment.created`, `approval.recorded`, `reminder.scheduled`, `annexure.rendered`, `company_document.expiry_warning`, `company_document.expired`, `reminder.due`, and `review.sla_overdue`. Subscribe only after contract-testing the payload your receiver expects. Event payload schemas need explicit versioning before a partner treats them as a permanent public contract.

## Webhook verification

TenderAI sends the exact JSON bytes with:

```text
X-TenderAI-Webhook-Id: <stable event ID>
X-TenderAI-Webhook-Timestamp: <Unix seconds>
X-TenderAI-Webhook-Signature: v1=<lowercase HMAC-SHA256 hex>
```

Verify before parsing or acting:

1. Read the bounded raw request bytes; do not reserialize JSON before verification.
2. Reject a timestamp outside a five-minute replay window.
3. Compute HMAC-SHA256 with the returned endpoint secret over `timestamp + "." + event_id + "." + raw_body`.
4. Compare the complete `v1=<hex>` value in constant time.
5. Atomically insert the event ID into a receiver deduplication table with a unique constraint. If it already exists, return the prior success without repeating side effects.
6. Persist the accepted event and return 2xx quickly; process business work asynchronously.

The envelope has `id`, `type`, `created_at`, and a `data` object. Treat fields as untrusted input even after signature verification and enforce tenant/account mapping in the receiver.

Delivery makes at most three bounded HTTP attempts per worker pass for transport errors and selected transient statuses (`408`, `425`, `429`, `500`, `502`, `503`, `504`). The outbox makes up to five durable passes by default with exponential delay. Redirects and permanent client errors fail without following the redirect. Receivers must therefore be idempotent and should keep an event ID longer than the maximum retry/recovery window.

## Go-live checklist

- Production tenant, owner, plan, quota, support, and billing identities are correct.
- Least-privilege service key is stored only in the partner secret manager.
- OIDC user mapping and role/scope matrix have been accepted.
- Exact production origins, hosts, CORS, CSP, webhook host, and egress firewall are configured.
- Widget is pinned, branded, localized by reviewed translators, accessible, and tested against production-like data.
- Metadata-only versus document-cited evidence is visibly distinguished.
- Webhook raw-body verification, replay window, deduplication, key rotation, and failure alerting pass.
- Idempotency, 429/backoff, timeouts, errors, immutable snapshot replay, and audit-chain checks pass.
- Data retention/deletion, incident contacts, restore targets, and pilot event dictionary are signed off.
- No claim of 200–500 tender accuracy is made until the evidence protocol passes.
