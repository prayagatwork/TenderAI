import type { CSSProperties } from "react";

export type WidgetState = "loading" | "error" | "empty" | "result";
export type ReadinessDecision = "ready" | "review" | "no_go";
export type RequirementStatus = "matched" | "weak" | "missing" | "unknown";
export type RequirementSeverity = "critical" | "secondary";

export interface SourceCitation {
  label?: string;
  page?: number | string;
  clause?: string;
  url?: string;
  excerpt?: string;
  sheet?: string;
  rowStart?: number;
  rowEnd?: number;
  table?: number;
  paragraph?: number;
  reference?: string;
  sourceObjectId?: string;
  extractionMethod?: string;
  approximatePage?: boolean;
}

export interface FinancialThreshold {
  amountInr: number;
  comparator: string;
  currency?: string;
  rawText?: string;
}

export interface ReadinessRequirement {
  id: string;
  title: string;
  status: RequirementStatus;
  severity: RequirementSeverity;
  evidence?: string;
  action?: string;
  confidence?: number;
  citations: SourceCitation[];
  reviewRequired?: boolean;
  reviewFlags?: string[];
  sourceObjectIds?: string[];
  thresholds?: FinancialThreshold[];
}

export interface TenderIdentity {
  reference: string;
  title: string;
  buyer?: string;
  dueAt?: string;
}

export interface PrimaryAction {
  id?: string;
  label?: string;
  url?: string;
}

export interface ReadinessResult {
  tender: TenderIdentity;
  score: number;
  decision: ReadinessDecision;
  summary: string;
  requirements: ReadinessRequirement[];
  automationConfidence?: number;
  updatedAt?: string;
  requestId?: string;
  fingerprint?: string;
  primaryAction?: PrimaryAction;
}

export interface WidgetError {
  title?: string;
  message?: string;
  retryable?: boolean;
  code?: string;
}

export interface PartnerBrand {
  name: string;
  logoUrl?: string;
  logoAlt?: string;
}

export interface WidgetTheme {
  accentColor?: string;
  style?: CSSProperties;
  styleNonce?: string;
}

export interface WidgetConfig {
  locale?: string;
  brand?: PartnerBrand;
  primaryActionLabel?: string;
  showPoweredBy?: boolean;
  theme?: WidgetTheme;
  messages?: Partial<WidgetMessages>;
}

export interface WidgetMessages {
  regionLabel: string;
  poweredBy: string;
  scoreLabel: string;
  decisionReady: string;
  decisionReview: string;
  decisionNoGo: string;
  evidenceLedger: string;
  requirements: string;
  matched: string;
  weak: string;
  missing: string;
  unknown: string;
  critical: string;
  secondary: string;
  evidence: string;
  requiredAction: string;
  source: string;
  page: string;
  clause: string;
  openSource: string;
  showDetails: string;
  hideDetails: string;
  primaryDefault: string;
  analysisInProgress: string;
  loadingBody: string;
  errorTitle: string;
  errorBody: string;
  retry: string;
  emptyTitle: string;
  emptyBody: string;
  updated: string;
  automationConfidence: string;
  humanReview: string;
  tenderReference: string;
  sourceExcerpt: string;
  noSource: string;
}

export interface WidgetActionDetail {
  actionId: string;
  tenderReference?: string;
  requestId?: string;
  fingerprint?: string;
  url?: string;
}

export interface CitationActionDetail {
  requirementId: string;
  citationIndex: number;
  citation: SourceCitation;
  url?: string;
}

export type ActionHandler<T> = (detail: T) => boolean | void;

export interface BidReadinessWidgetProps {
  data?: ReadinessResult | null;
  state?: WidgetState;
  error?: WidgetError | null;
  config?: WidgetConfig;
  onPrimaryAction?: ActionHandler<WidgetActionDetail>;
  onCitationOpen?: ActionHandler<CitationActionDetail>;
  onRetry?: () => void;
  className?: string;
}

export interface PartnerRequirementPayload {
  requirement_id?: unknown;
  requirement_type?: unknown;
  requirement?: unknown;
  canonical_document?: unknown;
  source_text?: unknown;
  source_field?: unknown;
  page_reference?: unknown;
  source_page?: unknown;
  source_url?: unknown;
  clause?: unknown;
  severity?: unknown;
  status?: unknown;
  evidence_needed?: unknown;
  matched_document?: unknown;
  confidence?: unknown;
  action_required?: unknown;
  citations?: unknown;
}

export interface PartnerReadinessPayload {
  partner_reference?: unknown;
  score?: unknown;
  eligibility_status?: unknown;
  request_id?: unknown;
  readiness_fingerprint?: unknown;
  requirement_matrix?: unknown;
  enterprise_evidence?: unknown;
  source_provenance?: unknown;
  automation_summary?: unknown;
  ai_assist?: unknown;
  widget_payload?: unknown;
  generated_at?: unknown;
}

export interface ImmutableReadinessSnapshot {
  public_id?: unknown;
  request_id?: unknown;
  external_reference?: unknown;
  tender_reference?: unknown;
  company_reference?: unknown;
  output_sha256?: unknown;
  created_at?: unknown;
  response: PartnerReadinessPayload;
}

export interface ImmutableReadinessEnvelope {
  snapshot: ImmutableReadinessSnapshot;
  replayed?: unknown;
}

export type PartnerReadinessInput =
  | PartnerReadinessPayload
  | ImmutableReadinessSnapshot
  | ImmutableReadinessEnvelope;

export interface PartnerReadinessAdapterOptions {
  tender?: Partial<TenderIdentity>;
  sourceBaseUrl?: string;
  updatedAt?: string;
}
