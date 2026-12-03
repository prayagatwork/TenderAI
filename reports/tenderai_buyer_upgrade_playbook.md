# TenderAI Buyer Website Upgrade Playbook

> **Historical integration snapshot (2026-07-07).** New integrations must use the versioned `/api/v1` contract and [current partner guide](../docs/partner-integration-guide.md); legacy `/api` examples below are retained only for context.

Date: 2026-07-07

## Positioning

TenderAI should be sold as a bid-readiness engine for existing tender platforms, not as a competing tender database.

Buyer pitch:

> You already help bidders discover tenders. TenderAI helps them decide whether they qualify, what evidence is missing, who must act, and what bid pack is ready for portal handoff.

## Best Website Upgrade Slots

1. Tender detail page
   - Add a `Check Bid Readiness` button.
   - Use `POST /api/reports/bid-readiness`.
   - Output: score, blockers, red flags, evidence matrix, bid action plan.

2. Daily alert email
   - Replace generic alert lists with bidder-specific ranked opportunities.
   - Use `POST /api/reports/bid-readiness/batch`.
   - Output: ranked tenders, no-go filtering, monetization signal.

3. Bidder dashboard
   - Add `Top tenders for this company`.
   - Use `GET /api/reports/shortlist/{company_id}`.
   - Output: go/review/no-go counts and recommended next step.

4. Document vault page
   - Add `Documents blocking bids`.
   - Use `GET /api/reports/document-gaps/{company_id}`.
   - Output: recurring missing documents, affected tenders, suggested readiness bundle.

5. Consultant workspace
   - Add `Export readiness brief`.
   - Use `GET /api/reports/{report_id}/brief.md`.
   - Output: Markdown report for client email, internal review, or bid desk handoff.

## Integration Modes

### Stateless API

Best for TenderDetail, Tender247, BidAssist, TenderTiger, TendersInfo, and TendersOnTime.

The buyer keeps their own tender database and sends TenderAI:

- Tender metadata.
- Requirement text.
- Bidder profile.
- Bidder document metadata.

TenderAI returns:

- Readiness score.
- Critical blockers.
- Requirement matrix.
- Owner-level action plan.
- Bid-pack manifest.
- Red flags.
- Monetization signal.
- Audit fingerprint.

### Managed Workspace

Best for Classic Tenders, National Tenders, and tender consultants.

The buyer uses TenderAI's internal company vault, report history, handoff package, and markdown brief export.

## Commercial Upsells Enabled

- Paid readiness report.
- Assisted bid pack.
- Document readiness pack.
- Human reviewer route.
- Portal handoff package.
- Premium alert ranking.

## Demo Flow

1. Open TenderAI.
2. Select a tender and company.
3. Click `Check Match`.
4. Show automation confidence and critical blockers.
5. Show bid action plan by owner.
6. Show compliance work order.
7. Show bid-pack manifest.
8. Show document gap upsell.
9. Export the Markdown readiness brief.

## Guardrails

- TenderAI does not auto-submit bids.
- TenderAI does not bypass CAPTCHA, DSC, OTP, login, or portal security.
- TenderAI produces bid-preparation intelligence and official portal handoff packages.
- Human review remains required for tender-specific legal/commercial interpretation.

## Why This Beats Generic Tender Search

Generic tender platforms answer:

> Which tenders exist?

TenderAI answers:

> Can this specific bidder bid, what blocks them, what documents are ready, who must act next, and what paid service should the platform sell?
