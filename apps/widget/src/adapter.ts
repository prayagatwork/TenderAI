import { clampScore, toSafeUrl } from "./security";
import type {
  FinancialThreshold,
  PartnerReadinessAdapterOptions,
  PartnerReadinessInput,
  PartnerReadinessPayload,
  ReadinessDecision,
  ReadinessRequirement,
  ReadinessResult,
  RequirementSeverity,
  RequirementStatus,
  SourceCitation
} from "./types";

type UnknownRecord = Record<string, unknown>;

interface EnvelopeMetadata {
  requestId?: string;
  tenderReference?: string;
  companyReference?: string;
  createdAt?: string;
}

interface RequirementCandidate {
  requirement: ReadinessRequirement;
  requirementType: string;
  canonicalDocument: string;
  matchLabels: string[];
  semanticKey: string;
  baseAction?: string;
}

const MAX_OVERLAY_SOURCE_TEXT = 4_000;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function envelopeMetadata(value: unknown): EnvelopeMetadata {
  if (!isRecord(value)) return {};
  const snapshot = isRecord(value.snapshot)
    ? value.snapshot
    : isRecord(value.response)
      ? value
      : undefined;
  if (!snapshot) return {};
  return {
    requestId: stringValue(snapshot.request_id) || undefined,
    tenderReference: stringValue(snapshot.tender_reference) || undefined,
    companyReference: stringValue(snapshot.company_reference) || undefined,
    createdAt: stringValue(snapshot.created_at) || undefined
  };
}

export function unwrapReadinessPayload(value: unknown): unknown {
  if (isRecord(value) && isRecord(value.snapshot) && isRecord(value.snapshot.response)) {
    return value.snapshot.response;
  }
  if (isRecord(value) && isRecord(value.response) && ("public_id" in value || "output_sha256" in value)) {
    return value.response;
  }
  return value;
}

function stringValue(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value.trim() : fallback;
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => stringValue(item)).filter(Boolean);
}

function boundedSourceText(value: unknown): string | undefined {
  const text = stringValue(value);
  if (!text) return undefined;
  return text.length <= MAX_OVERLAY_SOURCE_TEXT
    ? text
    : `${text.slice(0, MAX_OVERLAY_SOURCE_TEXT - 1)}…`;
}

function positiveInteger(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0
    ? value
    : undefined;
}

function normalizedMatchText(value: unknown): string {
  return stringValue(value)
    .normalize("NFKC")
    .toLocaleLowerCase("en")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

function uniqueSorted(values: Iterable<string>): string[] {
  return [...new Set([...values].filter(Boolean))].sort((left, right) => left.localeCompare(right, "en"));
}

function normalizedDecision(value: unknown): ReadinessDecision {
  const status = stringValue(value).toLowerCase().replace(/[\s-]+/g, "_");
  if (
    status.includes("no_go") ||
    status.includes("not_eligible") ||
    status.includes("ineligible") ||
    status === "blocked"
  ) {
    return "no_go";
  }
  if (status.includes("review") || status.includes("conditional")) return "review";
  if (status === "go" || status.includes("eligible") || status.includes("ready")) {
    return "ready";
  }
  return "review";
}

function normalizedStatus(value: unknown): RequirementStatus {
  const status = stringValue(value).toLowerCase();
  if (["matched", "ready", "verified", "controlled"].includes(status)) return "matched";
  if (["weak", "needs_review", "review", "ambiguous"].includes(status)) return "weak";
  if (["missing", "blocked"].includes(status)) return "missing";
  return "unknown";
}

function normalizedSeverity(value: unknown): RequirementSeverity {
  const severity = stringValue(value).toLowerCase();
  return severity.includes("critical") || severity.includes("disqual") ? "critical" : "secondary";
}

function structuralLocator(value: UnknownRecord): string | undefined {
  const sheet = stringValue(value.sheet ?? value.sheet_name);
  const rowStart = positiveInteger(value.rowStart ?? value.row_start);
  const rowEnd = positiveInteger(value.rowEnd ?? value.row_end);
  const table = positiveInteger(value.table ?? value.table_index);
  const paragraph = positiveInteger(value.paragraph ?? value.paragraph_index);
  const approximatePage = value.approximatePage === true || value.approximate_page === true;
  const parts: string[] = [];
  if (sheet) parts.push(`sheet ${sheet}`);
  if (rowStart) parts.push(`row ${rowEnd && rowEnd !== rowStart ? `${rowStart}–${rowEnd}` : rowStart}`);
  if (table) parts.push(`table ${table}`);
  if (paragraph) parts.push(`paragraph ${paragraph}`);
  if (approximatePage) parts.push("approximate page");
  return parts.length > 0 ? parts.join(" · ") : undefined;
}

function citationFromUnknown(value: unknown, sourceBaseUrl?: string): SourceCitation | undefined {
  if (!isRecord(value)) return undefined;
  const pageValue = value.page ?? value.page_number;
  const page = typeof pageValue === "number" ? pageValue : stringValue(pageValue) || undefined;
  const sheet = stringValue(value.sheet ?? value.sheet_name) || undefined;
  const rowStart = positiveInteger(value.rowStart ?? value.row_start);
  const rowEnd = positiveInteger(value.rowEnd ?? value.row_end);
  const table = positiveInteger(value.table ?? value.table_index);
  const paragraph = positiveInteger(value.paragraph ?? value.paragraph_index);
  const sourceObjectId = stringValue(value.sourceObjectId ?? value.source_object_id) || undefined;
  const citation: SourceCitation = {
    label:
      stringValue(value.label) ||
      stringValue(value.source) ||
      stringValue(value.source_document) ||
      sourceObjectId,
    page,
    clause: stringValue(value.clause) || structuralLocator(value),
    url: toSafeUrl(value.url ?? value.source_url, sourceBaseUrl),
    excerpt: boundedSourceText(value.excerpt ?? value.source_text),
    sheet,
    rowStart,
    rowEnd,
    table,
    paragraph,
    reference: stringValue(value.reference) || undefined,
    sourceObjectId,
    extractionMethod:
      stringValue(value.extractionMethod ?? value.extraction_method) || undefined,
    approximatePage:
      value.approximatePage === true || value.approximate_page === true ? true : undefined
  };
  return Object.values(citation).some((item) => item !== undefined && item !== "")
    ? citation
    : undefined;
}

function citationsForRequirement(item: UnknownRecord, sourceBaseUrl?: string): SourceCitation[] {
  const provided = Array.isArray(item.citations)
    ? item.citations
        .map((citation) => citationFromUnknown(citation, sourceBaseUrl))
        .filter((citation): citation is SourceCitation => Boolean(citation))
    : [];
  if (provided.length > 0) return provided;

  const pageValue = item.page_reference ?? item.source_page;
  const page =
    typeof pageValue === "number" ? pageValue : stringValue(pageValue) || undefined;
  const fallback: SourceCitation = {
    label: stringValue(item.source_field) || undefined,
    page,
    clause: stringValue(item.clause) || undefined,
    url: toSafeUrl(item.source_url, sourceBaseUrl),
    excerpt: stringValue(item.source_text) || undefined
  };
  return Object.values(fallback).some(Boolean) ? [fallback] : [];
}

function thresholdFromUnknown(value: unknown): FinancialThreshold | undefined {
  if (!isRecord(value)) return undefined;
  const amount = value.amount_inr ?? value.amountInr;
  const comparator = stringValue(value.comparator);
  if (
    typeof amount !== "number" ||
    !Number.isSafeInteger(amount) ||
    amount < 0 ||
    !comparator
  ) {
    return undefined;
  }
  return {
    amountInr: amount,
    comparator,
    currency: stringValue(value.currency) || undefined,
    rawText: stringValue(value.raw_text ?? value.rawText) || undefined
  };
}

function thresholdKey(value: FinancialThreshold): string {
  return JSON.stringify([value.amountInr, value.comparator, value.currency ?? "", value.rawText ?? ""]);
}

function uniqueThresholds(values: Iterable<FinancialThreshold>): FinancialThreshold[] {
  const byKey = new Map<string, FinancialThreshold>();
  for (const value of values) byKey.set(thresholdKey(value), value);
  return [...byKey.entries()]
    .sort(([left], [right]) => left.localeCompare(right, "en"))
    .map(([, value]) => value);
}

function citationKey(value: SourceCitation): string {
  return JSON.stringify([
    value.sourceObjectId ?? "",
    value.reference ?? "",
    value.label ?? "",
    value.page ?? "",
    value.sheet ?? "",
    value.rowStart ?? "",
    value.rowEnd ?? "",
    value.table ?? "",
    value.paragraph ?? "",
    value.clause ?? "",
    value.excerpt ?? "",
    value.url ?? "",
    value.extractionMethod ?? "",
    value.approximatePage === true
  ]);
}

function uniqueCitations(values: Iterable<SourceCitation>): SourceCitation[] {
  const byKey = new Map<string, SourceCitation>();
  for (const value of values) byKey.set(citationKey(value), value);
  return [...byKey.entries()]
    .sort(([left], [right]) => left.localeCompare(right, "en"))
    .map(([, value]) => value);
}

const REVIEW_FLAG_LABELS: Record<string, string> = {
  analysis_warning: "review the document-analysis warning",
  approximate_page_citation: "confirm the approximate page citation",
  document_level_citation_only: "confirm the exact clause location",
  engine_requires_human_review: "verify the extracted clause",
  human_review_required: "verify the extracted clause",
  missing_source_citation: "add an exact source citation"
};

function reviewFlagLabel(code: string): string {
  return REVIEW_FLAG_LABELS[code] ?? code.replace(/[_-]+/g, " ").slice(0, 120);
}

function actionWithReviewFlags(baseAction: string | undefined, flags: string[]): string | undefined {
  if (flags.length === 0) return baseAction;
  const review = `Human review: ${flags.map(reviewFlagLabel).join("; ")}.`;
  return baseAction ? `${baseAction} ${review}` : review;
}

function requirementFromUnknown(
  value: unknown,
  index: number,
  sourceBaseUrl?: string
): RequirementCandidate | undefined {
  if (!isRecord(value)) return undefined;
  const title = stringValue(value.requirement);
  if (!title) return undefined;
  const evidenceNeeded = stringArray(value.evidence_needed);
  const matchedDocument = stringValue(value.matched_document);
  const requirementType = normalizedMatchText(value.requirement_type);
  const canonicalDocument = normalizedMatchText(value.canonical_document);
  const baseAction = stringValue(value.action_required) || undefined;
  const id = stringValue(value.requirement_id, `REQ-${String(index + 1).padStart(3, "0")}`);
  return {
    requirement: {
      id,
      title,
      status: normalizedStatus(value.status),
      severity: normalizedSeverity(value.severity),
      evidence: matchedDocument || evidenceNeeded.join(", ") || undefined,
      action: baseAction,
      confidence: value.confidence === undefined ? undefined : clampScore(value.confidence),
      citations: citationsForRequirement(value, sourceBaseUrl)
    },
    requirementType,
    canonicalDocument,
    matchLabels: uniqueSorted(
      [title, value.source_text, value.canonical_document, ...evidenceNeeded].map(normalizedMatchText)
    ),
    semanticKey: `matrix|${normalizedMatchText(id)}`,
    baseAction
  };
}

function matchingOverlayReviewFlags(overlay: UnknownRecord, item: UnknownRecord): string[] {
  const codes = stringArray(item.review_flags);
  if (Array.isArray(overlay.review_flags)) {
    const analysisId = stringValue(item.analysis_id);
    const sourceObjectId = stringValue(item.source_object_id);
    const clauseId = stringValue(item.clause_id);
    for (const rawFlag of overlay.review_flags) {
      if (!isRecord(rawFlag)) continue;
      const code = stringValue(rawFlag.code);
      if (!code) continue;
      const flagAnalysisId = stringValue(rawFlag.analysis_id);
      const flagSourceObjectId = stringValue(rawFlag.source_object_id);
      const flagClauseId = stringValue(rawFlag.clause_id);
      if (
        flagAnalysisId &&
        flagSourceObjectId &&
        flagAnalysisId === analysisId &&
        flagSourceObjectId === sourceObjectId &&
        (!flagClauseId || flagClauseId === clauseId)
      ) {
        codes.push(code);
      }
    }
  }
  if (item.requires_human_review === true && codes.length === 0) {
    codes.push("human_review_required");
  }
  return uniqueSorted(codes);
}

function overlayRequirementFromUnknown(
  value: unknown,
  overlay: UnknownRecord,
  sourceBaseUrl?: string
): RequirementCandidate | undefined {
  if (!isRecord(value)) return undefined;
  const requirementType = normalizedMatchText(value.requirement_type);
  const canonicalDocument = normalizedMatchText(value.canonical_document);
  const sourceText = boundedSourceText(value.source_text);
  const label = stringValue(value.label);
  const title = label || stringValue(value.canonical_document) || sourceText?.slice(0, 180);
  if (!title) return undefined;
  const fallbackId = normalizedMatchText(
    `${requirementType} ${canonicalDocument} ${label} ${sourceText ?? ""}`
  )
    .replace(/\s+/g, "-")
    .slice(0, 64);
  const clauseId = stringValue(value.clause_id) || `EVIDENCE-${fallbackId || "UNIDENTIFIED"}`;

  const evidenceNeeded = stringArray(value.evidence_needed);
  const thresholds = Array.isArray(value.thresholds)
    ? uniqueThresholds(
        value.thresholds
          .map(thresholdFromUnknown)
          .filter((threshold): threshold is FinancialThreshold => Boolean(threshold))
      )
    : [];
  let flags = matchingOverlayReviewFlags(overlay, value);
  const sourceObjectId = stringValue(value.source_object_id);
  const citationPayload = isRecord(value.citation) ? value.citation : {};
  const citationPrecision = stringValue(value.citation_precision);
  const hasSourceCitation =
    citationPrecision !== "missing" &&
    Boolean(stringValue(citationPayload.source_document) && stringValue(citationPayload.reference));
  if (!hasSourceCitation) flags = uniqueSorted([...flags, "missing_source_citation"]);
  if (citationPrecision === "approximate" || citationPayload.approximate_page === true) {
    flags = uniqueSorted([...flags, "approximate_page_citation"]);
  }
  if (citationPrecision === "document_only") {
    flags = uniqueSorted([...flags, "document_level_citation_only"]);
  }
  const citation = hasSourceCitation
    ? citationFromUnknown(
        {
          ...citationPayload,
          source_object_id: sourceObjectId,
          source_text: sourceText
        },
        sourceBaseUrl
      )
    : undefined;
  const thresholdEvidence = thresholds
    .map((threshold) =>
      threshold.rawText || `${threshold.comparator} ${threshold.currency || "INR"} ${threshold.amountInr}`
    )
    .join(", ");
  const evidence = [
    thresholdEvidence ? `Threshold: ${thresholdEvidence}` : "",
    evidenceNeeded.length > 0 ? `Required evidence: ${evidenceNeeded.join(", ")}` : ""
  ]
    .filter(Boolean)
    .join(" · ") || undefined;
  const confidenceValue = typeof value.confidence === "number" ? value.confidence : undefined;
  const confidence =
    confidenceValue === undefined
      ? undefined
      : clampScore(confidenceValue >= 0 && confidenceValue <= 1 ? confidenceValue * 100 : confidenceValue);
  const requirement: ReadinessRequirement = {
    id: clauseId,
    title,
    status: flags.length > 0 || value.requires_human_review === true ? "weak" : "unknown",
    severity: normalizedSeverity(value.severity),
    evidence,
    action: actionWithReviewFlags(undefined, flags),
    confidence,
    citations: citation ? [citation] : [],
    reviewRequired: flags.length > 0 || value.requires_human_review === true,
    reviewFlags: flags.length > 0 ? flags : undefined,
    sourceObjectIds: sourceObjectId ? [sourceObjectId] : undefined,
    thresholds: thresholds.length > 0 ? thresholds : undefined
  };
  const semanticKey = JSON.stringify([
    requirementType,
    canonicalDocument,
    normalizedMatchText(label),
    normalizedMatchText(sourceText),
    thresholds.map(thresholdKey)
  ]);
  return {
    requirement,
    requirementType,
    canonicalDocument,
    matchLabels: uniqueSorted(
      [label, value.canonical_document, sourceText, ...evidenceNeeded].map(normalizedMatchText)
    ),
    semanticKey
  };
}

function mergeCandidates(base: RequirementCandidate, incoming: RequirementCandidate): RequirementCandidate {
  const reviewFlags = uniqueSorted([
    ...(base.requirement.reviewFlags ?? []),
    ...(incoming.requirement.reviewFlags ?? [])
  ]);
  const sourceObjectIds = uniqueSorted([
    ...(base.requirement.sourceObjectIds ?? []),
    ...(incoming.requirement.sourceObjectIds ?? [])
  ]);
  const thresholds = uniqueThresholds([
    ...(base.requirement.thresholds ?? []),
    ...(incoming.requirement.thresholds ?? [])
  ]);
  const baseAction = base.baseAction ?? incoming.baseAction;
  return {
    ...base,
    baseAction,
    matchLabels: uniqueSorted([...base.matchLabels, ...incoming.matchLabels]),
    requirement: {
      ...base.requirement,
      evidence: base.requirement.evidence || incoming.requirement.evidence,
      action: actionWithReviewFlags(baseAction, reviewFlags),
      confidence: base.requirement.confidence ?? incoming.requirement.confidence,
      citations: uniqueCitations([
        ...base.requirement.citations,
        ...incoming.requirement.citations
      ]),
      reviewRequired:
        base.requirement.reviewRequired === true ||
        incoming.requirement.reviewRequired === true ||
        reviewFlags.length > 0,
      reviewFlags: reviewFlags.length > 0 ? reviewFlags : undefined,
      sourceObjectIds: sourceObjectIds.length > 0 ? sourceObjectIds : undefined,
      thresholds: thresholds.length > 0 ? thresholds : undefined
    }
  };
}

function candidateTypesCompatible(left: RequirementCandidate, right: RequirementCandidate): boolean {
  return !left.requirementType || !right.requirementType || left.requirementType === right.requirementType;
}

function matrixMatchIndex(
  matrix: RequirementCandidate[],
  evidence: RequirementCandidate
): number | undefined {
  const idIndex = matrix.findIndex((candidate) => candidate.requirement.id === evidence.requirement.id);
  if (idIndex >= 0) return idIndex;

  const semanticMatches = matrix
    .map((candidate, index) => ({ candidate, index }))
    .filter(({ candidate }) => {
      if (!candidateTypesCompatible(candidate, evidence)) return false;
      if (
        candidate.canonicalDocument &&
        evidence.canonicalDocument &&
        candidate.canonicalDocument === evidence.canonicalDocument
      ) {
        return true;
      }
      return candidate.matchLabels.some((label) => evidence.matchLabels.includes(label));
    });
  if (semanticMatches.length === 1) return semanticMatches[0]?.index;

  const typeMatches = matrix
    .map((candidate, index) => ({ candidate, index }))
    .filter(
      ({ candidate }) =>
        Boolean(evidence.requirementType) && candidate.requirementType === evidence.requirementType
    );
  return typeMatches.length === 1 ? typeMatches[0]?.index : undefined;
}

function mergedRequirements(
  payload: PartnerReadinessPayload,
  sourceBaseUrl?: string
): ReadinessRequirement[] {
  const matrix = Array.isArray(payload.requirement_matrix)
    ? payload.requirement_matrix
        .map((item, index) => requirementFromUnknown(item, index, sourceBaseUrl))
        .filter((item): item is RequirementCandidate => Boolean(item))
    : [];
  const overlay = isRecord(payload.enterprise_evidence) ? payload.enterprise_evidence : {};
  const cited = Array.isArray(overlay.evidence)
    ? overlay.evidence
        .map((item) => overlayRequirementFromUnknown(item, overlay, sourceBaseUrl))
        .filter((item): item is RequirementCandidate => Boolean(item))
        .sort((left, right) => {
          const semantic = left.semanticKey.localeCompare(right.semanticKey, "en");
          return semantic || left.requirement.id.localeCompare(right.requirement.id, "en");
        })
    : [];
  const unmatched = new Map<string, RequirementCandidate>();
  for (const evidence of cited) {
    const matchIndex = matrixMatchIndex(matrix, evidence);
    if (matchIndex !== undefined) {
      const current = matrix[matchIndex];
      if (current) matrix[matchIndex] = mergeCandidates(current, evidence);
      continue;
    }
    const existing = unmatched.get(evidence.semanticKey);
    unmatched.set(evidence.semanticKey, existing ? mergeCandidates(existing, evidence) : evidence);
  }
  return [
    ...matrix.map(({ requirement }) => requirement),
    ...[...unmatched.values()].map(({ requirement }) => requirement)
  ];
}

function nestedRecord(parent: PartnerReadinessPayload, key: keyof PartnerReadinessPayload): UnknownRecord {
  const value = parent[key];
  return isRecord(value) ? value : {};
}

export function adaptPartnerReadiness(
  input: PartnerReadinessInput,
  options: PartnerReadinessAdapterOptions = {}
): ReadinessResult {
  const metadata = envelopeMetadata(input);
  const payload = unwrapReadinessPayload(input) as PartnerReadinessPayload;
  if (!isRecord(payload)) throw new TypeError("Readiness payload must be an object.");

  const aiAssist = nestedRecord(payload, "ai_assist");
  const automation = nestedRecord(payload, "automation_summary");
  const widget = nestedRecord(payload, "widget_payload");
  const requirements = mergedRequirements(payload, options.sourceBaseUrl);

  const reference =
    stringValue(options.tender?.reference) ||
    stringValue(payload.partner_reference) ||
    metadata.tenderReference ||
    "Unassigned tender";
  const title =
    stringValue(options.tender?.title) ||
    stringValue(widget.headline) ||
    "Bid readiness check";
  const summary =
    stringValue(aiAssist.executive_summary) ||
    stringValue(widget.headline) ||
    stringValue(automation.recommended_next_step) ||
    "Review the evidence ledger before deciding whether to bid.";

  return {
    tender: {
      reference,
      title,
      buyer: stringValue(options.tender?.buyer) || metadata.companyReference || undefined,
      dueAt: stringValue(options.tender?.dueAt) || undefined
    },
    score: clampScore(payload.score),
    decision: normalizedDecision(payload.eligibility_status ?? widget.status),
    summary,
    requirements,
    automationConfidence:
      automation.automation_confidence === undefined
        ? undefined
        : clampScore(automation.automation_confidence),
    updatedAt: options.updatedAt || stringValue(payload.generated_at) || metadata.createdAt,
    requestId: stringValue(payload.request_id) || metadata.requestId,
    fingerprint: stringValue(payload.readiness_fingerprint) || undefined,
    primaryAction: {
      id: "assisted-bid-pack",
      label: stringValue(widget.primary_cta) || undefined
    }
  };
}
