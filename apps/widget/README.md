# TenderAI Bid Readiness Widget

A compact, white-label evidence ledger for embedding source-cited bid-readiness results inside an existing tender platform. The package ships as both a React component and a self-registering Web Component with Shadow DOM isolation.

This package is an industry release candidate. Pin an exact build, complete sandbox contract/accessibility/security testing, and follow the [partner integration guide](../../docs/partner-integration-guide.md) before production. A displayed requirement is “source-cited” only when its payload contains reviewed document-analysis evidence. When an immutable readiness response includes `enterprise_evidence`, the adapter joins its cited clauses into the evidence ledger; `metadata_only` responses remain uncited and review-required.

## What it includes

- Result, loading, error, and empty states
- Auditable requirement rows with page/clause citations
- English and Hindi UI copy, plus a locale registration API
- CSS-variable theming and partner logo/name configuration
- Keyboard-native disclosures, visible focus, screen-reader labels, and reduced-motion support
- HTTPS URL validation and `noopener noreferrer` source links
- Credential-free BFF loading plus an optional memory-only, exact-origin widget session
- A browser-safe integration model: no API key, bearer token, or admin secret attributes
- Cancelable, bubbling, composed Custom Events for partner-owned actions

## Install and build

```bash
cd apps/widget
npm install
npm run test
npm run build
npm run build:demo
```

Use `npm run dev` for the interactive state and locale demo at `http://127.0.0.1:5184`.

## React

```tsx
import {
  adaptPartnerReadiness,
  BidReadinessWidget
} from "@tenderai/readiness-widget";

const result = adaptPartnerReadiness(apiResponse, {
  tender: {
    reference: "GEM/2026/B/6140927",
    title: "Integrated facility management"
  }
});

<BidReadinessWidget
  data={result}
  config={{
    locale: "en",
    brand: {
      name: "Partner Intelligence",
      logoUrl: "https://partner.example/logo.svg"
    },
    theme: { accentColor: "#4f46e5" }
  }}
  onPrimaryAction={(event) => openBidPackFlow(event)}
/>
```

The React entry treats `react` and `react-dom` as peer dependencies. It injects scoped widget styles so there is no separate CSS import.

## Web Component

Load the ES module build through the package/bundler or from your own static asset host:

```html
<script type="module" src="/assets/tender-ai-widget.js"></script>

<tender-ai-readiness
  partner-name="Partner Intelligence"
  partner-logo-url="https://partner.example/logo.svg"
  locale="en"
  accent-color="#4f46e5"
></tender-ai-readiness>

<script type="module">
  const widget = document.querySelector("tender-ai-readiness");
  widget.data = readinessResult;

  widget.addEventListener("tenderai:primary-action", (event) => {
    openBidPackFlow(event.detail);
  });
</script>
```

The IIFE build is emitted at `dist/element/tender-ai-widget.iife.js` for classic script environments. The default tag is `tender-ai-readiness`; `defineTenderAIWidget("your-brand-readiness")` can register another valid tag name.

### Credential-free BFF report loading (recommended default)

The element can fetch a browser-safe report projection:

```html
<tender-ai-readiness
  data-url="https://partner.example/public/readiness/report_01J2W6R18Q"
  tender-reference="GEM/2026/B/6140927"
  tender-title="Integrated facility management"
></tender-ai-readiness>
```

Without a configured `apiOrigin`, `data-url` uses `GET` with `credentials: "omit"` and no authorization header. It requires HTTPS (HTTP is allowed only on localhost), rejects redirects, limits responses to 1.5 MB, and rejects query parameters named like API keys, tokens, or secrets. Use a backend-for-frontend or an opaque report ID. Never place a partner API key, bearer token, admin key, bidder document URL, or personal data in HTML attributes.

The endpoint may return a `ReadinessResult`, a TenderAI partner-readiness response, the immutable v1 analysis envelope `{ "snapshot": { "response": { ... } } }`, or the direct snapshot returned by `GET /api/v1/snapshots/{snapshot_id}`. The adapter preserves snapshot request, tender, company, and creation metadata where available. Configure CORS for the exact partner origin when the endpoint is cross-origin.

### Source-cited enterprise evidence

`adaptPartnerReadiness` reads the immutable response's `enterprise_evidence.evidence` array in addition to the legacy `requirement_matrix`. It deterministically merges compatible requirements, deduplicates repeated clauses and citations, and retains source-object IDs, exact financial thresholds, page/sheet/row/table locators, source excerpts, and human-review flags. Existing matrix status, matched-document evidence, action, and ordering remain authoritative. An uncited overlay item is shown as review-required without inventing a source link or citation.

### Short-lived v1 widget session (optional)

Use this flow only when the browser must read a TenderAI API report projection directly. The partner backend—not browser JavaScript—mints the short-lived token:

```http
POST https://api.tenderai.example/api/v1/widget/sessions
X-API-Key: <partner service credential>
Content-Type: application/json

{
  "external_user_id": "customer-42",
  "snapshot_id": "snp_01J2W6R18Q",
  "tender_reference": "EXT-001",
  "company_reference": "External Bidder",
  "allowed_origin": "https://portal.partner.example",
  "locale": "en",
  "ttl_seconds": 300
}
```

The partner backend should expose the returned session to its already-authenticated page through a same-origin, `Cache-Control: no-store` endpoint. Configure the element entirely in JavaScript before inserting it into the document:

```js
const session = await fetch("/internal/tenderai-widget-session", {
  method: "POST",
  credentials: "same-origin",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ tenderReference: "EXT-001" })
}).then((response) => response.json());

const widget = document.createElement("tender-ai-readiness");
widget.apiOrigin = "https://api.tenderai.example"; // exact HTTPS origin, no path
widget.sessionToken = session.token;               // write-only, memory-only setter
widget.setAttribute(
  "data-url",
  "https://api.tenderai.example/api/v1/snapshots/snap_01J2W6R18Q"
);
document.querySelector("#readiness-slot").append(widget);
```

`setSessionToken(token)` is equivalent to the write-only `sessionToken` property. `clearWidgetSession()` erases the token. Changing `apiOrigin` or disconnecting the element also erases it; a reconnected element must receive a new/current session token.

Session mode has deliberately strict behavior:

- `apiOrigin` is a JavaScript property only and accepts an exact HTTPS origin without credentials, path, query, or fragment.
- The token is accepted only through the JavaScript setter/method. It has no getter, attribute, config field, URL parameter, DOM reflection, storage write, log, or event-detail representation.
- Setting `apiOrigin` switches the element into session mode. A missing token fails closed instead of falling back to a credential-free request.
- `Authorization: Bearer …` is sent only when `new URL(dataUrl).origin` exactly equals the configured API origin.
- Fetch uses `credentials: "omit"` and `redirect: "error"`; redirect flags, opaque redirects, and response-origin drift are rejected.
- Ready, error, CTA, and citation events never include the token. Error events expose only a stable error code.

Do not call `/api/v1/widget/sessions` from the browser or ship the partner `X-API-Key` to JavaScript. The default session is read-only and bound server-side to one immutable `snapshot_id`, registered page origin, tenant, partner, tender, and company. Keep its TTL short. Use explicit `analysis_create` mode only when the browser truly must create a readiness run; prefer doing that work in the partner backend.

## Attributes and properties

| Attribute | Purpose |
| --- | --- |
| `partner-name` | White-label brand name |
| `partner-logo-url` | HTTPS logo URL |
| `locale` | `en`, `hi`, or a registered locale |
| `accent-color` | Hex accent color only |
| `primary-action-label` | Overrides the one primary CTA |
| `show-powered-by` | `false`, `0`, or `off` hides attribution |
| `data-url` | Safe JSON report projection |
| `state` | `loading`, `error`, `empty`, or `result` |
| `tender-reference`, `tender-title`, `buyer-name` | Adapter context for partner API responses |

Set richer values through the `data`, `config`, `error`, and `state` DOM properties. Call `refresh()` to reload `data-url`.

Session-only JavaScript APIs are intentionally absent from the attribute table:

| JavaScript API | Purpose |
| --- | --- |
| `apiOrigin = "https://api.example"` | Pins authenticated requests to one exact HTTPS origin and clears any previous token |
| `sessionToken = token` | Write-only in-memory token assignment; requires `apiOrigin` first |
| `setSessionToken(token)` | Method equivalent of the write-only setter |
| `clearWidgetSession()` | Aborts any current request and erases the in-memory token |

## Events

All events bubble through the Shadow DOM boundary and are composed. Action events are cancelable.

| Event | Detail |
| --- | --- |
| `tenderai:primary-action` | `actionId`, tender reference, request ID, fingerprint, safe URL |
| `tenderai:citation-open` | Requirement ID, citation index, citation, safe URL |
| `tenderai:retry` | Current error code; cancel to own retry behavior |
| `tenderai:ready` | Report identity after a `data-url` load |
| `tenderai:error` | Stable error code only |

The widget never submits a bid or navigates the primary CTA itself. The host platform owns authorization, checkout, workflow creation, and official-portal handoff.

## Theme variables

Set variables on the component or any ancestor. Shadow DOM inherits them.

```css
tender-ai-readiness {
  --tai-accent: #4f46e5;
  --tai-accent-soft: #eef0ff;
  --tai-saffron: #c76a09;
  --tai-danger: #b83a3f;
  --tai-success: #14785a;
  --tai-ink: #172033;
  --tai-muted: #64718a;
  --tai-line: #dbe1eb;
  --tai-canvas: #f3f5f9;
  --tai-surface: #ffffff;
  --tai-radius: 14px;
  --tai-font: "Your Sans", sans-serif;
  --tai-mono: "Your Mono", monospace;
}
```

For a strict Content Security Policy, pass `config.theme.styleNonce` to the React component/element property. Allow the widget asset from your own static origin; do not weaken `script-src` with `unsafe-inline`.

## Add a locale

```ts
import { getWidgetMessages, registerWidgetLocale } from "@tenderai/readiness-widget";

registerWidgetLocale("mr", {
  ...getWidgetMessages("en"),
  regionLabel: "बोली तयारी विश्लेषण"
  // Override every message with reviewed Marathi copy before production.
});
```

Tender text and bidder evidence remain source-language content; only interface labels are localized.

## Production integration checklist

1. Return a minimized report projection—not raw bidder documents—from a tenant-authorized backend.
2. Preserve `requestId`, readiness fingerprint, source page, clause, and excerpt in every result.
3. Validate the partner origin and report ownership server-side; CORS is not authorization.
4. Listen for CTA events and perform RBAC/entitlement checks in the host application.
5. Send analytics from the host using pseudonymous report IDs; do not put bidder PII in event details.
6. Keep final bid submission human-controlled and show the current report version to the reviewer.
7. Mint `/api/v1/widget/sessions` only from a trusted backend and never disclose its service API key.
8. Apply a strict CSP and prevent XSS; origin binding cannot protect a token after hostile JavaScript executes in the allowed page origin.
9. Never persist widget session tokens in local storage, session storage, IndexedDB, cookies, URLs, telemetry, or error reporting.
10. Pin the widget build by exact version/digest and rehearse rollback; do not load an unpinned `latest` asset.
11. Distinguish metadata-only readiness from document-cited evidence in product copy and analytics.
12. Complete the [release-readiness checklist](../../docs/release-readiness-checklist.md), including the real human-reviewed benchmark, before making accuracy claims.
