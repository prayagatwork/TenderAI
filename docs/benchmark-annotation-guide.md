# Human-reviewed document-intelligence benchmark

This is the required annotation and acceptance protocol for TenderAI document intelligence. The release gate is designed for 200–500 genuinely human-reviewed tender packages. Unit tests and synthetic fixtures prove code behavior; they are not evidence of production extraction quality.

## Non-negotiable evidence rule

Never claim that TenderAI has been benchmarked on 200–500 tenders until all of the following exist:

- the source packages, lawful use/retention record, and frozen SHA-256 manifest;
- human annotations for every in-scope clause, including misses and true negatives;
- reviewer identity, review version, adjudication log, and dataset selection method;
- a run produced by `scripts/run_intelligence_benchmark.py` against the frozen corpus;
- the full report with sample count, format mix, dataset fingerprint, engine version, failures, and gate result;
- an independent sign-off that the reported corpus and output match the retained evidence.

Do not fabricate cases, copy one package under multiple IDs, mark model output as human truth, silently drop failed files, tune on the accepted corpus and reuse its score, or quote a unit-test result as a buyer benchmark. Until the evidence exists, say: **“The benchmark harness is implemented; the 200–500 tender human-reviewed acceptance study is pending.”**

## 1. Define the evaluation contract

Before selecting documents, agree with the pilot buyer on:

- procurement domains, portals, document languages, time period, and expected file formats;
- the eligibility clause taxonomy and whether fees/submission instructions are in scope;
- exact-value rules for INR, comparators, time periods, exemptions, consortium/JV conditions, and amendments;
- what counts as the authoritative source when a notice, corrigendum, schedule, and annexure conflict;
- whether a multi-file tender is supplied as one bounded ZIP package or a single authoritative file;
- target metrics and the escalation rule for a critical false eligibility conclusion.

The current engine taxonomy includes turnover, net worth, solvency, similar-work/experience, EMD, tender fee, GST, PAN, EPFO, ESIC, authorization, non-blacklisting, OEM authorization, JV/consortium, and signing/upload rules. If a buyer needs a different class, add and test it before annotation rather than forcing it into an unrelated label.

## 2. Select 200–500 representative packages

One benchmark case should represent one independently sourced tender package. Package related files in a bounded ZIP when all files are needed for the ground truth. Deduplicate by source reference and content hash.

Build the sample from a documented sampling frame, not from files the engine already handles well. Stratify across:

- native-text PDFs, scanned/OCR PDFs, DOCX, XLSX, CSV/TSV, HTML/text, and multi-file ZIPs;
- clean files and difficult but valid files: rotated scans, low contrast, dense tables, repeated headers, merged cells, and mixed units;
- English, Hindi, and every language marketed to the buyer;
- different authorities, categories, value bands, package sizes, and tender vintages;
- positive clauses, explicit exemptions/prohibitions, amendments, and true-negative packages;
- exact PDF citations and spreadsheet sheet/row citations; treat DOCX page numbers as approximate.

Publish counts for each stratum. Small strata must be reported separately even if the aggregate passes. Keep a separate development corpus for tuning. Freeze the release corpus before running the candidate engine; after inspecting release errors, any engine change requires a new versioned run and explicit disclosure that the same corpus has been seen.

## 3. Reviewer workflow

Use procurement analysts who understand the agreed taxonomy. Give reviewers the original package and annotation instructions without showing TenderAI predictions.

1. Reviewer A reads the complete package and marks every in-scope clause.
2. Reviewer B independently reviews at least every critical financial/eligibility clause and a risk-based sample of the rest. For an initial release, double-reviewing the full corpus is preferred.
3. An adjudicator resolves disagreements using the authoritative-source rule. The accepted manifest contains only adjudicated truth.
4. Record the final reviewer/adjudicator workforce ID in `reviewer` and the immutable guideline revision in `review_version`. Keep the full disagreement log outside the manifest.
5. Run automated validation for unique case IDs, path safety, SHA-256, required metadata, allowed field values, and locator bounds.
6. Randomly audit at least 10% after adjudication, including all packages with no expected clauses and all critical threshold disagreements.

Do not use a shared reviewer login. Pseudonymous workforce IDs are acceptable if the identity mapping is retained by the authorized buyer. Reviewers must disclose conflicts and must not approve annotations generated only by the model.

## 4. Annotation rules

Create one `expected_clauses` entry for each distinct in-scope requirement. Repeated text is one requirement only when it has the same legal meaning and evidence; separate different thresholds, periods, lots, bidder types, or exemption conditions.

### Required fields

- `requirement_type`: agreed taxonomy value, for example `financial_turnover`.
- `canonical_document`: normalized evidence type when applicable, for example `turnover`, `gst`, or `experience`.
- `label`: optional human-readable distinction when the same type appears more than once.
- `source_contains`: a short, distinctive excerpt from the authoritative clause. Use the minimum text needed and avoid personal data.

### Financial thresholds

- Store `threshold_inr` as an integer number of rupees, not paise and not a formatted string. For example, ₹2.5 crore is `25000000`.
- Use `comparator` values `gte`, `lte`, `gt`, `lt`, `eq`, or `unspecified` exactly as the clause states.
- Do not infer a turnover requirement from estimated tender value, EMD, or tender fee.
- If the clause expresses a formula rather than one scalar, document the rule in the adjudication log and add code support before treating it as an exact-value annotation.
- Capture each lot/category threshold separately when it changes eligibility.

### Periods

- Use `period_count` and `period_unit` only when explicitly supported by the source.
- Normalize “last three financial years” as count `3`, unit `financial_year`.
- Do not convert ambiguous words such as “recent” into a number.
- When fiscal-year or date-range semantics cannot be represented by the manifest fields, retain the evidence in the adjudication log and do not pretend the current gate evaluates it.

### Citations

- PDF: record the one-based rendered `page_number` containing the authoritative clause. Verify against the preserved file, not a viewer's document-label offset.
- XLSX/CSV: record `sheet_name` where applicable and the one-based populated `row_number` containing the clause.
- Tables: cite the row containing the requirement, not merely a table title.
- DOCX: the engine's page number is a logical estimate based on explicit breaks. Do not set `page_number` for the exact-citation gate; use `source_contains`, review paragraph/table evidence separately, and report DOCX pagination as approximate.
- ZIP: cite the member filename and member-local locator through the engine output.

If a requirement spans pages/rows, choose the location containing the operative threshold or condition and preserve a note in the adjudication log.

### Negatives and amendments

- A case can have an empty expectation list only after a reviewer confirms there are no in-scope clauses in the complete package.
- Annotate “not required,” “exempt,” “not allowed,” and corrigendum replacements according to their actual modality; do not convert every keyword occurrence into a positive requirement.
- The latest valid corrigendum controls when the evaluation contract says it supersedes the original. Retain both source documents in the package.

## 5. Manifest format

The loader accepts a JSON list, `{ "cases": [...] }`, or one JSON object per line in `.jsonl`. Paths are resolved under `--document-root`; traversal and oversized files are rejected. Include a SHA-256 for every case even though the loader permits it to be omitted.

```json
{
  "cases": [
    {
      "case_id": "buyer-a-2026-0001",
      "file": "packages/buyer-a-2026-0001.zip",
      "filename": "buyer-a-2026-0001.zip",
      "media_type": "application/zip",
      "sha256": "<64 lowercase hexadecimal characters>",
      "reviewer": "reviewer-017",
      "review_version": "buyer-a-guideline-v1.0",
      "expected_clauses": [
        {
          "requirement_type": "financial_turnover",
          "canonical_document": "turnover",
          "label": "Average annual turnover",
          "threshold_inr": 25000000,
          "comparator": "gte",
          "period_count": 3,
          "period_unit": "financial_year",
          "page_number": 14,
          "source_contains": "average annual turnover not less than"
        },
        {
          "requirement_type": "statutory_registration",
          "canonical_document": "gst",
          "page_number": 17,
          "source_contains": "valid GST registration"
        }
      ]
    }
  ]
}
```

For a spreadsheet case, use `sheet_name` and `row_number` instead of a PDF page. Unknown case or clause fields fail validation, which prevents silent schema drift.

Store the manifest, corpus, guideline, selection-frame export, adjudication log, and license/consent record in a segregated access-controlled location. Do not commit buyer documents to the source repository.

## 6. Run the frozen benchmark

Use a dedicated tenant and a named engine/dataset release:

```bash
cd apps/api
python scripts/run_intelligence_benchmark.py \
  /secure/benchmark/manifest.json \
  --document-root /secure/benchmark/documents \
  --dataset-name buyer-a-acceptance-2026q3-v1 \
  --tenant-slug buyer-a-benchmark \
  --created-by release-approver-04 \
  --include-case-results \
  --require-gate
```

`--require-gate` exits non-zero when acceptance fails. Retain the console result and persisted report. Case-level output may contain filenames and error detail, so keep it in the restricted benchmark evidence store rather than general logs.

The current code gate requires:

| Metric | Minimum |
| --- | ---: |
| Unique reviewed cases | 200–500 |
| Precision | 0.90 |
| Recall | 0.90 |
| Exact INR threshold accuracy | 0.95 |
| Period accuracy | 0.90 |
| Exact citation accuracy | 0.98 |
| p95 extraction latency | 15,000 ms or lower |
| Extraction completion | Every case succeeds |
| Review metadata | Every case has reviewer and review version |
| Annotation coverage | At least one human-reviewed threshold, period, and citation annotation; representative coverage must also pass manual review |

Comparator accuracy, source-support accuracy, F1, extraction success, format-level precision/recall, latency, and annotation counts are reported even where they are not code gates. Do not hide a weak subgroup behind an aggregate pass.

## 7. Acceptance review

An acceptance packet must include:

- dataset size, selection dates, buyer/domain/language/format distribution, and exclusions;
- manifest and dataset fingerprints, engine version, dependency/container digest, and run timestamp;
- aggregate metrics plus per-format and agreed high-risk subgroup results;
- numerator and denominator for every metric and a confidence interval calculated by the buyer-approved statistical method;
- all failed cases, false-positive/false-negative severity, OCR usage/failures, and adjudication outcomes;
- confirmation that critical conclusions link to exact source evidence and approximate locations are labeled;
- security/privacy approval for corpus handling and deletion date;
- named model-risk/product approver and buyer acceptance decision.

The code reports point estimates; it does not currently calculate confidence intervals or certify statistical power. Add those in the acceptance analysis rather than implying the point estimate is a guarantee.

A code-gate pass can still be rejected for a critical false eligibility decision, material language/format subgroup failure, data leakage, licensing issue, or unrepresentative selection. Conversely, do not override a failed code gate with a narrative waiver and continue to market the release as benchmark-passed; fix, version, rerun, and disclose.

## 8. Regression policy

Rerun the frozen benchmark for any extraction, OCR, parser, threshold, citation, dependency, or model-version change. Compare both aggregate and case-level deltas. A previously correct critical clause becoming incorrect blocks release even if the aggregate remains above threshold.

Refresh the corpus on a scheduled basis to cover new portal templates and document distributions without deleting historical runs. Version every guideline and manifest change. Never overwrite an accepted report; create a new benchmark run and retain the previous fingerprint for traceability.
