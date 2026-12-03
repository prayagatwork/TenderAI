# Pilot outcome measurement plan

The pilot must prove buyer value, not only feature completion. TenderAI records extraction quality, analyst effort, paid conversion, submission, and win/loss events, but the partner and TenderAI must agree on event semantics before launch. A metric without a stable denominator is not sales evidence.

## 1. Pilot questions

Answer these in order:

1. Does document intelligence meet the frozen, human-reviewed acceptance gate?
2. Does the workflow reduce analyst effort without increasing critical eligibility errors?
3. Do users engage with cited reports and convert to paid reports or bid packs?
4. Do assisted bids reach submission with an auditable approval trail?
5. After outcomes mature, is win rate or qualified-pipeline value better than the agreed comparison cohort?
6. Is the measured customer value large enough to support the proposed platform fee and usage price?

Do not use win rate as the first launch gate: procurement outcomes lag and depend on price, competition, and bidder quality outside TenderAI's control.

## 2. Cohort and baseline

Choose a fixed pilot window, normally 6–12 weeks, plus enough follow-up for bid outcomes. Define:

- eligible partner users and tender categories;
- an assisted cohort and a comparable pre-pilot or concurrent control cohort;
- exclusion rules decided before viewing results;
- the unit of analysis: one unique tender-company readiness analysis;
- a conversion attribution window and a win/loss maturity date;
- the buyer's current analyst-time measurement method and paid funnel definition.

Prefer a randomized or phased rollout when operationally possible. Otherwise match cohorts by authority, category, value band, document count, deadline, bidder maturity, and analyst experience. Report selection bias rather than claiming causality from a before/after comparison.

The API scorecard treats fewer than 30 completed analyses as directional. A commercial decision should use a sample-size/power calculation agreed by the buyer's analyst; “30” is a caveat threshold, not proof of statistical significance.

## 3. Canonical event protocol

Send partner-supplied events to `POST /api/v1/outcomes` using a stable `external_event_id`. The ID is unique within the authenticated partner ownership scope and idempotent: a replay with identical data returns the original event, while reuse with different data is rejected.

A newly created `/api/v1/analyses/readiness` snapshot already records one `analysis_completed` outcome with external ID `analysis:<snapshot-id>` and cohort metadata from `integration_surface`. Do not post a second completion event for that analysis; retries of the same readiness `Idempotency-Key` do not create another. Keep the snapshot-to-experiment/order mapping in the partner measurement ledger for richer cohort reconciliation.

Recommended IDs use pseudonymous internal identifiers:

```text
analysis:<analysis-id>:started
analysis:<analysis-id>:completed
analysis:<analysis-id>:reviewed
analysis:<analysis-id>:report-viewed
analysis:<analysis-id>:paid-report
workspace:<workspace-id>:bid-pack-purchased
workspace:<workspace-id>:submitted
workspace:<workspace-id>:won
workspace:<workspace-id>:lost
```

Never put company names, emails, document numbers, tender contents, or payment details in an event ID or metadata. Use allowlisted categorical metadata only, such as partner surface, cohort, tender category, language, and experiment arm.

| Event type | Emit exactly when | Counting rule |
| --- | --- | --- |
| `analysis_started` | User submits a valid analysis request | At most once per analysis |
| `analysis_completed` | Automatically recorded when a new readiness snapshot succeeds | Primary analysis denominator; do not post a duplicate through `/outcomes` |
| `review_completed` | Human reviewer records the final disposition | Put baseline and assisted minutes here only |
| `report_viewed` | Authenticated user visibly opens the report | At most once per user/analysis for funnel reporting |
| `paid_report` | Payment/entitlement for the report is final | At most once per analysis; reverse/refund outside this schema must be reconciled separately |
| `bid_pack_purchased` | Bid-pack order is final | At most once per workspace/order |
| `submitted` | Human confirms official-portal submission | Workspace must be approved or ready for handoff |
| `won` / `lost` | Authoritative procurement outcome is known | Workspace must already be submitted; exactly one terminal outcome |
| `withdrawn` | Bidder withdraws before a final outcome | Record reason category without free-text PII |

The current scorecard sums `baseline_minutes` and `analyst_minutes` across every outcome row. To prevent double-counting, only the single `review_completed` event for each analysis carries those values; all partner-supplied events use zero otherwise.

Example:

```http
POST /api/v1/outcomes
Authorization: Bearer <OIDC access token>
Content-Type: application/json

{
  "external_event_id": "analysis:8f9d2:reviewed",
  "workspace_public_id": "ws_example",
  "event_type": "review_completed",
  "analyst_minutes": 24,
  "baseline_minutes": 62,
  "revenue_paise": 0,
  "metadata": {
    "cohort": "assisted",
    "category": "facilities",
    "language": "en"
  }
}
```

Use the partner order ledger as the financial source of truth. `revenue_paise` is integer INR paise attributed to the event; do not send projected pipeline as realized revenue.

## 4. KPI definitions

| KPI | Definition | Guardrail |
| --- | --- | --- |
| Extraction precision | Correct extracted in-scope clauses / all extracted in-scope clauses | Frozen human-reviewed corpus; report sample and subgroup mix |
| Extraction recall | Correct extracted in-scope clauses / all human-annotated in-scope clauses | Missing clauses count as false negatives |
| Exact threshold accuracy | Correct INR amount among annotated threshold requirements | Comparator reported separately; no tolerance rounding |
| Citation accuracy | Exact page or sheet/row locator among annotated citations | Approximate DOCX pages disclosed separately |
| Analyst minutes saved | Sum of baseline minutes minus assisted minutes, floored at zero by the API | Also report distribution and negative cases outside aggregate scorecard |
| Time reduction rate | Minutes saved / baseline minutes | Baseline measurement method must remain stable |
| Paid conversion rate | Paid report plus bid-pack events / completed analysis events | One conversion event per agreed unit; API caps display at 100%, so reconcile duplicates |
| Submission rate | Submitted workspaces / qualified, approved workspaces | Not directly calculated by current scorecard; calculate in buyer BI |
| Win rate | Wins / (wins + losses) for outcome-matured submitted bids | Exclude unresolved bids; compare matched cohorts |
| Attributed revenue | Sum of finalized event revenue in paise | Reconcile refunds, taxes, and duplicate orders with finance |
| Human-review escape rate | Critical errors found after final approval / approved analyses | Maintain separately; target zero for pilot launch |

`GET /api/v1/outcomes/scorecard?start=<UTC>&end=<UTC>` returns counts, aggregate time reduction, paid conversion, win rate, attributed revenue, and the latest persisted benchmark metrics. The default window is 30 days; explicit periods must include a timezone and cannot exceed 366 days.

The scorecard does not currently provide medians, percentiles, cohort splits, unique-user funnels, refunds, confidence intervals, or causal estimates. Calculate those from the buyer's pseudonymous event/finance dataset and reconcile totals to TenderAI.

## 5. Data-quality controls

Before launch:

- publish a data dictionary with owner, trigger, ID format, allowed metadata, source of truth, and late-arrival policy for each event;
- verify clock synchronization and use UTC timestamps at system boundaries;
- test duplicate retries, changed-payload conflicts, workspace transition failures, and tenant isolation;
- confirm event IDs and metadata contain no direct identifiers;
- make one team accountable for reconciling analysis, workflow, payment, and submission counts.

During the pilot, reconcile daily for the first week and weekly afterward:

- API analysis count versus partner analysis-start/completion ledger;
- paid events and attributed revenue versus final orders/refunds;
- submitted/won/lost states versus workspace and procurement records;
- time-bearing review events versus time-study sample;
- latest benchmark fingerprint versus the accepted release record;
- missing, duplicate, late, impossible-order, or cross-cohort events.

Freeze the scorecard query window and export on the review date. Late outcomes belong to a versioned follow-up report, not a silent rewrite of the original decision.

## 6. Pilot acceptance gates

Agree exact commercial targets with the buyer before launch. A strong default release decision requires all of these:

- the 200–500 case benchmark passes the code gates and independent acceptance review;
- no confirmed cross-tenant exposure, unauthorized download, critical audit-chain failure, or released malicious file;
- every customer-facing eligibility conclusion carries source evidence and human-review routing for low confidence;
- median analyst review time improves by at least 50% versus the matched baseline, with sample size and interval disclosed;
- critical post-approval error/escape count is zero, or the pilot stops for remediation;
- paid conversion or attach rate improves against the pre-agreed baseline/control by the contracted target;
- at least 95% of eligible analyses have complete event linkage and at least 90% of sampled time records pass audit;
- restore, incident, SSO/RBAC, rate-limit, webhook-signature, and worker recovery rehearsals pass.

The repository's API computes aggregate time reduction, not the median. The median gate must be calculated in the signed pilot analysis from per-analysis measurements.

## 7. Commercial evidence and pricing

Translate accepted outcomes into buyer economics:

```text
monthly labour value
  = verified analyst hours saved per month × buyer's loaded hourly cost

monthly conversion value
  = incremental paid conversions × verified contribution margin

risk value
  = avoided rework / missed-deadline / compliance cost accepted by the buyer

conservative monthly value
  = labour value + conversion value + accepted risk value
```

Use realized volumes and contribution margin, not list price or tender value. Present low/base/high cases and exclude benefits that cannot be traced to the pilot. A price increase is defensible when annual contract value remains a buyer-approved fraction of conservative realized value and service/security obligations are costed.

The platform exposes metered readiness analyses, document pages, annexure exports, webhook deliveries, and a monthly billing quote. Treat the catalog as a commercial configuration to validate, not proof that a buyer will pay it. Grandfathering, minimum commits, support, data residency, custom SSO, SLA credits, benchmark refreshes, and professional services belong in the contract.

## 8. Final pilot report

Publish a versioned, buyer-approved report containing:

- pilot design, dates, cohorts, exclusions, and data-completeness rate;
- benchmark evidence and limitations;
- minutes saved distribution, median, confidence interval, and outliers;
- funnel counts and conversion definitions at every stage;
- realized revenue reconciliation and conservative ROI;
- submissions and only outcome-matured win/loss analysis;
- human overrides, critical errors, incidents, downtime, and support load;
- subgroup results by format/language/category without exposing bidder identity;
- decision: stop, remediate/retest, extend pilot, or contract, with owners and dates.

Never turn directional pilot data into a universal accuracy, conversion, or win-rate claim. Every external claim must name the sample, period, buyer context, metric definition, and material caveat.
