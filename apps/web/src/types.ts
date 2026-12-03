export type Tender = {
  id: number;
  source_portal: string;
  tender_id: string;
  reference_number: string;
  title: string;
  buyer_organisation: string;
  buyer_department: string;
  tender_type: string;
  tender_category: string;
  product_category: string;
  work_description: string;
  location: string;
  pincode: string;
  tender_value_inr: string;
  emd_amount_inr: string;
  tender_fee_inr: string;
  published_date: string;
  submission_deadline: string;
  bid_opening_date: string;
  period_of_work_days: string;
  required_documents: string;
  document_names: string;
  document_links: string;
  detail_url: string;
  source_url: string;
  status: string;
  extraction_confidence: number;
  data_quality_score: number;
  data_quality_label: "listing_only" | "partial" | "enriched";
  missing_core_fields: string;
  document_cache_status?: "ready" | "partial" | "manual_upload_required" | "unavailable";
  documents_cached?: number;
  documents_total?: number;
};

export type TenderList = {
  total: number;
  items: Tender[];
};

export type TenderEnrichmentRun = {
  source_portal: string;
  requested: number;
  enriched: number;
  already_enriched: number;
  handoff_required: number;
  failed: number;
  items: Array<{
    tender_id: number;
    reference_number: string;
    title: string;
    status: "enriched" | "already_enriched" | "handoff_required" | "failed";
    data_quality_score: number;
    message: string;
  }>;
};

export type TenderDocumentClauseRun = {
  tender_id: number;
  document_index: number;
  document_name: string;
  media_type: string;
  pages_extracted: number;
  clauses_found: number;
  requirements_added: number;
  extraction_status: "clauses_extracted" | "no_text_extracted" | "no_clauses_found";
  message: string;
  clauses: Array<{
    clause_id: string;
    requirement_type: string;
    label: string;
    source_text: string;
    source_document: string;
    page_reference: string;
    severity: "critical" | "secondary";
    canonical_document: string;
    threshold_inr: number;
    period: string;
    confidence: number;
    evidence_needed: string[];
  }>;
};

export type TenderDocumentImport = {
  tender_id: number;
  cached: number;
  rejected: number;
  cached_document_names: string[];
  items: Array<{
    file_name: string;
    status: "cached" | "rejected";
    message: string;
  }>;
};

export type Company = {
  id: number;
  tenant_id: number;
  name: string;
  legal_name: string;
  industry: string;
  location: string;
  gstin: string;
  pan: string;
  annual_turnover_inr: string;
  years_experience: number;
  capabilities: string;
  certifications: string;
};

export type CompanyCreate = {
  name: string;
  legal_name?: string;
  industry?: string;
  location?: string;
  gstin?: string;
  pan?: string;
  annual_turnover_inr?: string;
  years_experience?: number;
  capabilities?: string;
  certifications?: string;
};

export type CompanyDeletion = {
  company_id: number;
  company_name: string;
  documents_deleted: number;
  reports_deleted: number;
  workspaces_detached: number;
  files_deleted: number;
  files_retained: number;
};

export type CompanyDocument = {
  id: number;
  company_id: number;
  document_type: string;
  file_name: string;
  storage_path: string;
  status: string;
  confidence: number;
  uploaded_at: string;
};

export type CompanyDocumentCreate = {
  document_type: string;
  file_name: string;
  status?: string;
  confidence?: number;
};

export type CompanyDocumentUpdate = {
  document_type: string;
  file_name: string;
  status: string;
  confidence: number;
};

export type CompanyDocumentValidation = {
  document_id: number;
  document_type: string;
  file_name: string;
  expected_type: string;
  detected_type: string;
  verdict: "matched" | "filename_match" | "mismatch" | "needs_file" | "needs_review";
  confidence: number;
  filename_score: number;
  content_score: number;
  signals: string[];
  warnings: string[];
  extracted_text_preview: string;
  updated_status: string;
};

export type BidCopilotEvidence = {
  source_type: "readiness" | "tender" | "company" | "vault" | "deadline";
  label: string;
  detail: string;
  status: "positive" | "watch" | "risk" | "neutral";
};

export type BidCopilotResponse = {
  tender_id: number;
  company_id: number;
  question: string;
  answer: string;
  confidence: number;
  analysis_mode: "grounded_rules" | "llm_assisted" | "fallback_rules";
  llm_used: boolean;
  review_required: boolean;
  evidence: BidCopilotEvidence[];
  recommended_actions: string[];
  suggested_questions: string[];
};

export type RfpResponseDraft = {
  tender_id: number;
  company_id: number;
  question: string;
  tone: "technical" | "formal" | "concise" | "compliance";
  draft: string;
  evidence_used: string[];
  assumptions: string[];
  follow_up_actions: string[];
  confidence: number;
};

export type MonetizationSignalDetails = {
  upsell_type: string;
  suggested_price_band: string;
  sales_copy: string;
  reason: string;
  estimated_hours_saved: number;
  estimated_manual_review_minutes: number;
  bid_support_revenue_opportunity: string;
};

export type AiAssist = {
  analysis_mode: "rules_only" | "llm_assisted" | "fallback_rules";
  ai_confidence: number;
  review_required: boolean;
  llm_used: boolean;
  executive_summary: string;
  buyer_explanation: string;
  sales_copy: string;
};

export type MatchReport = {
  id: number;
  tender_id: number;
  company_id: number;
  score: number;
  eligibility_status: string;
  deadline_risk: string;
  missing_documents: string;
  weak_documents: string;
  strengths: string;
  recommendations: string;
  source_provenance: string;
  model_version: string;
  created_at: string;
  score_breakdown: Record<string, number>;
  evidence_matrix: Array<{
    requirement: string;
    status: "matched" | "weak" | "missing" | "unknown";
    matched_document: string;
    document_status: string;
    confidence: number;
    reason: string;
  }>;
  score_rationale: string[];
  requirement_matrix: Array<{
    requirement_id: string;
    requirement_type: string;
    requirement: string;
    source_text: string;
    source_field: string;
    severity: "critical" | "secondary";
    status: "matched" | "weak" | "missing" | "unknown";
    threshold_inr: number;
    period: string;
    evidence_needed: string[];
    matched_document: string;
    document_status: string;
    confidence: number;
    action_required: string;
    owner: string;
    disqualification_risk: "critical_blocker" | "review_blocker" | "secondary_gap" | "controlled";
  }>;
  bid_plan: Array<{
    step_id: string;
    priority: "P0" | "P1" | "P2";
    owner: string;
    status: "blocked" | "needs_review" | "ready";
    action: string;
    reason: string;
  }>;
  bid_pack_manifest: Array<{
    requirement_id: string;
    document_name: string;
    source: "vault" | "manual_compilation";
    readiness: "ready" | "needs_review" | "missing";
    action_required: string;
  }>;
  automation_summary: {
    total_requirements: number;
    ready_requirements: number;
    review_requirements: number;
    missing_requirements: number;
    critical_blockers: number;
    automation_confidence: number;
    estimated_prep_saved_minutes: number;
    estimated_review_remaining_minutes: number;
    recommended_next_step: string;
  } | null;
  red_flags: string[];
  monetization_signal: string;
  monetization_signal_details: MonetizationSignalDetails | null;
  ai_assist: AiAssist | null;
  readiness_fingerprint: string;
};

export type PromptContract = {
  prompt_version: string;
  system_prompt: string;
  master_prompt: string;
};

export type PortalHandoffPackage = {
  prompt_version: string;
  executive_summary: {
    bid_confidence_score: number;
    go_no_go: "Go" | "Review" | "No-Go";
    rationale: string;
  };
  compliance_matrix: Array<{
    requirement_id: string;
    requirement_type: "technical_eligibility" | "financial_turnover" | "joint_venture" | "emd_tender_fee" | "document_pack";
    source_text_verbatim: string;
    page_reference: string;
    severity_level: "Critical" | "Secondary";
  }>;
  bid_readiness_gap_matrix: Array<{
    requirement_id: string;
    required_evidence: string;
    vault_status: "matched" | "missing" | "weak" | "not_applicable" | "ambiguous";
    mapped_vault_file: string;
    action_required: string;
    disqualification_risk: "Critical" | "Secondary";
  }>;
  compliance_mapping: Array<{
    requirement_id: string;
    tender_clause_code: string;
    vault_file: string;
    provenance: string;
    verification_status: "verified_metadata" | "needs_human_review" | "missing";
  }>;
  portal_handoff_package: {
    manifest: Array<{
      requirement_id: string;
      document_name: string;
      source: "vault" | "tender_source" | "manual_compilation";
      upload_readiness: "ready" | "needs_review" | "missing";
    }>;
    prefilled_form_metadata: Record<string, string>;
    final_compliance_verification_report: string;
    portal_handoff_constraints: string[];
  };
  anomalies_risks: string[];
};

export type TenderShortlist = {
  company_id: number;
  company_name: string;
  generated_at: string;
  total_considered: number;
  go_count: number;
  review_count: number;
  no_go_count: number;
  items: Array<{
    tender_id: number;
    reference_number: string;
    title: string;
    buyer_organisation: string;
    submission_deadline: string;
    score: number;
    eligibility_status: string;
    deadline_risk: string;
    data_quality_score: number;
    automation_confidence: number;
    critical_blockers: number;
    ready_requirements: number;
    missing_requirements: number;
    recommended_next_step: string;
    monetization_signal: string;
    red_flags: string[];
  }>;
};

export type DocumentGapAnalytics = {
  company_id: number;
  company_name: string;
  generated_at: string;
  tenders_analyzed: number;
  vault_documents: number;
  verified_documents: number;
  expired_or_review_documents: number;
  top_gaps: Array<{
    evidence: string;
    missing_count: number;
    weak_count: number;
    critical_blocker_count: number;
    affected_tender_ids: number[];
    affected_references: string[];
    recommended_action: string;
    monetization_signal: string;
  }>;
  recommended_bundle: string;
};

export type Metrics = {
  tenders: number;
  companies: number;
  reports: number;
  open_tenders: number;
  source_count: number;
  reachable_sources: number;
  manual_sources: number;
  blocked_sources: number;
  avg_match_score: number;
  parser_success_rate: number;
  document_extraction_success_rate: number;
  average_data_quality_score: number;
  enriched_tenders: number;
};

export type ProductionReadiness = {
  status: "market_ready" | "action_required";
  generated_at: string;
  environment: string;
  api_key_auth_required: boolean;
  checks: Array<{
    key: string;
    label: string;
    status: "pass" | "warn" | "fail";
    detail: string;
    remediation: string;
  }>;
};

export type PartnerUsageSummary = {
  generated_at: string;
  total_requests: number;
  unique_buyers: number;
  llm_assisted_requests: number;
  avg_score: number;
  critical_blocker_rate: number;
  high_revenue_opportunities: number;
  estimated_hours_saved: number;
  latest_requests: Array<{
    id: number;
    request_id: string;
    buyer_account_id: string;
    partner_reference: string;
    integration_surface: string;
    tender_reference: string;
    company_name: string;
    score: number;
    eligibility_status: string;
    critical_blockers: number;
    missing_requirements: number;
    monetization_signal: string;
    bid_support_revenue_opportunity: string;
    estimated_hours_saved: number;
    analysis_mode: string;
    llm_used: boolean;
    readiness_fingerprint: string;
    created_at: string;
  }>;
};

export type TenderSource = {
  id: number;
  name: string;
  adapter: string;
  source_type: string;
  acquisition_mode: string;
  access_policy: string;
  document_strategy: string;
  url: string;
  frequency: string;
  enabled: boolean;
  health_status: string;
  last_checked_at: string | null;
  last_success_at: string | null;
  last_records_found: number;
  last_error: string;
  operator_action: string;
  notes: string;
  tender_count: number;
  created_at: string;
};

export type TenderListingPreview = {
  source_portal: string;
  listing_type: string;
  title: string;
  reference_number: string;
  closing_date: string;
  bid_opening_date: string;
  detail_url: string;
  source_url: string;
};

export type SourceRun = {
  source_name: string;
  adapter: string;
  url: string;
  acquisition_mode: string;
  document_strategy: string;
  source_health: string;
  status: string;
  records_found: number;
  records_inserted: number;
  duplicates: number;
  sample: TenderListingPreview[];
  error_message: string;
  operator_action: string;
};

export type TenderImportRow = {
  source_portal?: string;
  listing_type?: string;
  title: string;
  reference_number?: string;
  closing_date?: string;
  bid_opening_date?: string;
  detail_url?: string;
  source_url?: string;
};

export type TenderImportRequest = {
  source_name: string;
  source_url: string;
  records: TenderImportRow[];
};

export type ScraperRun = {
  id: number;
  source_id: number | null;
  status: string;
  records_found: number;
  records_inserted: number;
  error_message: string;
  started_at: string;
  finished_at: string | null;
};
