import type {
  BidCopilotResponse,
  Company,
  CompanyCreate,
  CompanyDeletion,
  CompanyDocument,
  CompanyDocumentCreate,
  CompanyDocumentUpdate,
  CompanyDocumentValidation,
  DocumentGapAnalytics,
  MatchReport,
  Metrics,
  PartnerUsageSummary,
  PortalHandoffPackage,
  ProductionReadiness,
  PromptContract,
  RfpResponseDraft,
  ScraperRun,
  SourceRun,
  Tender,
  TenderDocumentClauseRun,
  TenderDocumentImport,
  TenderEnrichmentRun,
  TenderImportRequest,
  TenderListingPreview,
  TenderList,
  TenderShortlist,
  TenderSource
} from "../types";

const DEMO_NOW = "2026-08-28T09:00:00.000Z";

let nextCompanyId = 3;
let nextDocumentId = 109;
let nextTenderId = 105;
let nextReportId = 9003;
let nextRunId = 604;

let tenders: Tender[] = [
  {
    id: 101,
    source_portal: "CPPP eProcure",
    tender_id: "2026_NHAI_812345_1",
    reference_number: "NHAI/PIU/DEL/2026/117",
    title: "Annual maintenance of service roads and drainage assets in Delhi NCR",
    buyer_organisation: "National Highways Authority of India",
    buyer_department: "Project Implementation Unit Delhi",
    tender_type: "Open Tender",
    tender_category: "Works",
    product_category: "Civil maintenance",
    work_description:
      "Routine civil maintenance, pothole repairs, drain cleaning, lane marking support, and site manpower for NHAI assets across Delhi NCR.",
    location: "Delhi NCR",
    pincode: "110001",
    tender_value_inr: "184000000",
    emd_amount_inr: "3680000",
    tender_fee_inr: "11800",
    published_date: "2026-08-24",
    submission_deadline: "2026-09-12 15:00",
    bid_opening_date: "2026-09-15 11:30",
    period_of_work_days: "365",
    required_documents:
      "GST registration|PAN card|EPFO registration|ESIC registration|Similar work completion certificate above INR 9 crore|CA certified turnover for last 3 years|Tender acceptance letter|Notarized affidavit for non-blacklisting",
    document_names: "NIT.pdf|BOQ.xlsx|Eligibility_Annexure.pdf|Form_of_Agreement.pdf",
    document_links:
      "https://eprocure.gov.in/eprocure/app?component=%24DirectLink&page=FrontEndTenderDetails&service=direct&session=demo1|https://eprocure.gov.in/eprocure/app?component=%24DirectLink&page=FrontEndTenderDetails&service=direct&session=demo2|https://eprocure.gov.in/eprocure/app?component=%24DirectLink&page=FrontEndTenderDetails&service=direct&session=demo3|https://eprocure.gov.in/eprocure/app?component=%24DirectLink&page=FrontEndTenderDetails&service=direct&session=demo4",
    detail_url: "https://eprocure.gov.in/eprocure/app",
    source_url: "https://eprocure.gov.in/eprocure/app",
    status: "open",
    extraction_confidence: 0.92,
    data_quality_score: 91,
    data_quality_label: "enriched",
    missing_core_fields: "",
    document_cache_status: "manual_upload_required",
    documents_cached: 2,
    documents_total: 4
  },
  {
    id: 102,
    source_portal: "GeM",
    tender_id: "GEM/2026/B/5432101",
    reference_number: "GEM/2026/B/5432101",
    title: "Facility management services for regional passport offices",
    buyer_organisation: "Ministry of External Affairs",
    buyer_department: "Consular, Passport and Visa Division",
    tender_type: "Bid",
    tender_category: "Services",
    product_category: "Facility management",
    work_description:
      "Integrated housekeeping, helpdesk, consumables management, supervisor staffing, and monthly SLA reporting across six regional passport offices.",
    location: "Mumbai, Pune, Ahmedabad",
    pincode: "400001",
    tender_value_inr: "96000000",
    emd_amount_inr: "1920000",
    tender_fee_inr: "0",
    published_date: "2026-08-21",
    submission_deadline: "2026-09-05 18:00",
    bid_opening_date: "2026-09-06 12:00",
    period_of_work_days: "730",
    required_documents:
      "GST registration|PAN card|Labour license undertaking|Minimum annual turnover INR 4 crore|Experience certificate for public sector facility management|ESIC registration|EPFO registration",
    document_names: "Bid_Document.pdf|SLA_Schedule.pdf|Price_Bid_Format.xlsx",
    document_links: "https://bidplus.gem.gov.in/all-bids|https://bidplus.gem.gov.in/all-bids|https://bidplus.gem.gov.in/all-bids",
    detail_url: "https://bidplus.gem.gov.in/all-bids",
    source_url: "https://bidplus.gem.gov.in/all-bids",
    status: "open",
    extraction_confidence: 0.88,
    data_quality_score: 84,
    data_quality_label: "enriched",
    missing_core_fields: "",
    document_cache_status: "ready",
    documents_cached: 3,
    documents_total: 3
  },
  {
    id: 103,
    source_portal: "Maharashtra eTender",
    tender_id: "2026_MHADA_445981_1",
    reference_number: "MHADA/EE/EAST/2026/44",
    title: "Repairs and waterproofing of residential blocks in Mumbai eastern suburbs",
    buyer_organisation: "Maharashtra Housing and Area Development Authority",
    buyer_department: "Executive Engineer East Division",
    tender_type: "Open Tender",
    tender_category: "Works",
    product_category: "Building repairs",
    work_description:
      "Civil repair, terrace waterproofing, plumbing rectification, debris disposal, safety barricading, and completion documentation.",
    location: "Mumbai",
    pincode: "400051",
    tender_value_inr: "52000000",
    emd_amount_inr: "1040000",
    tender_fee_inr: "5600",
    published_date: "2026-08-18",
    submission_deadline: "2026-09-01 17:30",
    bid_opening_date: "2026-09-04 15:00",
    period_of_work_days: "180",
    required_documents:
      "GST registration|PAN card|PWD registration|Similar work completion certificate|Turnover certificate|Solvency certificate|Affidavit for non-blacklisting",
    document_names: "Tender_Notice.pdf|Technical_Eligibility.pdf|BOQ.xls",
    document_links: "https://mahatenders.gov.in/nicgep/app|https://mahatenders.gov.in/nicgep/app|https://mahatenders.gov.in/nicgep/app",
    detail_url: "https://mahatenders.gov.in/nicgep/app",
    source_url: "https://mahatenders.gov.in/nicgep/app",
    status: "open",
    extraction_confidence: 0.8,
    data_quality_score: 76,
    data_quality_label: "partial",
    missing_core_fields: "bid_opening_date",
    document_cache_status: "partial",
    documents_cached: 1,
    documents_total: 3
  },
  {
    id: 104,
    source_portal: "CPPP eProcure",
    tender_id: "2026_DGQA_772010_1",
    reference_number: "DGQA/QC/LAB/2026/19",
    title: "Calibration and upkeep of quality control laboratory equipment",
    buyer_organisation: "Directorate General of Quality Assurance",
    buyer_department: "Central Quality Control Lab",
    tender_type: "Limited Tender",
    tender_category: "Services",
    product_category: "Laboratory services",
    work_description:
      "AMC, preventive calibration, documentation, and emergency repairs for testing instruments used by a government quality lab.",
    location: "Kanpur",
    pincode: "208004",
    tender_value_inr: "18000000",
    emd_amount_inr: "360000",
    tender_fee_inr: "0",
    published_date: "2026-08-26",
    submission_deadline: "2026-09-18 15:00",
    bid_opening_date: "2026-09-19 11:00",
    period_of_work_days: "365",
    required_documents:
      "GST registration|PAN card|OEM authorization or MAF|ISO 9001 certificate|Experience certificate for calibration services|Bank solvency certificate",
    document_names: "Tender_Schedule.pdf|Technical_Scope.pdf",
    document_links: "https://eprocure.gov.in/eprocure/app|https://eprocure.gov.in/eprocure/app",
    detail_url: "https://eprocure.gov.in/eprocure/app",
    source_url: "https://eprocure.gov.in/eprocure/app",
    status: "open",
    extraction_confidence: 0.66,
    data_quality_score: 58,
    data_quality_label: "listing_only",
    missing_core_fields: "document_links|buyer_department|eligibility_clauses",
    document_cache_status: "unavailable",
    documents_cached: 0,
    documents_total: 2
  }
];

let companies: Company[] = [
  {
    id: 1,
    tenant_id: 1,
    name: "Avinya Infra Services",
    legal_name: "Avinya Infra Services Private Limited",
    industry: "Civil Works",
    location: "Delhi NCR",
    gstin: "07AAECA0000A1Z5",
    pan: "AAECA0000A",
    annual_turnover_inr: "250000000",
    years_experience: 7,
    capabilities: "civil maintenance, road repairs, manpower deployment, facility services, waterproofing",
    certifications: "GST, EPFO, ESIC, ISO 9001, MSME"
  },
  {
    id: 2,
    tenant_id: 1,
    name: "Shakti Facilities",
    legal_name: "Shakti Facilities Management LLP",
    industry: "Facility Management",
    location: "Mumbai",
    gstin: "27ABBCS0000B1Z8",
    pan: "ABBCS0000B",
    annual_turnover_inr: "118000000",
    years_experience: 5,
    capabilities: "housekeeping, helpdesk operations, technical manpower, consumables management",
    certifications: "GST, EPFO, ESIC, Labour license"
  }
];

let documentsByCompany: Record<number, CompanyDocument[]> = {
  1: [
    { id: 101, company_id: 1, document_type: "GST Registration", file_name: "gst_registration_2026.pdf", storage_path: "demo://company/1/gst", status: "verified", confidence: 0.98, uploaded_at: "2026-07-03T10:15:00.000Z" },
    { id: 102, company_id: 1, document_type: "PAN Card", file_name: "pan_card.pdf", storage_path: "demo://company/1/pan", status: "verified", confidence: 0.99, uploaded_at: "2026-07-03T10:17:00.000Z" },
    { id: 103, company_id: 1, document_type: "EPFO Registration", file_name: "epfo_certificate.pdf", storage_path: "demo://company/1/epfo", status: "verified", confidence: 0.94, uploaded_at: "2026-07-04T08:30:00.000Z" },
    { id: 104, company_id: 1, document_type: "ESIC Registration", file_name: "esic_certificate.pdf", storage_path: "demo://company/1/esic", status: "verified", confidence: 0.93, uploaded_at: "2026-07-04T08:35:00.000Z" },
    { id: 105, company_id: 1, document_type: "Experience Certificate", file_name: "nhai_similar_work_completion.pdf", storage_path: "demo://company/1/experience", status: "verified", confidence: 0.91, uploaded_at: "2026-07-10T13:00:00.000Z" },
    { id: 106, company_id: 1, document_type: "Turnover Certificate", file_name: "ca_turnover_certificate_fy23_26.pdf", storage_path: "demo://company/1/turnover", status: "needs_review", confidence: 0.78, uploaded_at: "2026-07-14T09:25:00.000Z" }
  ],
  2: [
    { id: 107, company_id: 2, document_type: "GST Registration", file_name: "shakti_gst_registration.pdf", storage_path: "demo://company/2/gst", status: "verified", confidence: 0.97, uploaded_at: "2026-08-01T11:00:00.000Z" },
    { id: 108, company_id: 2, document_type: "ESIC Registration", file_name: "shakti_esic_certificate.pdf", storage_path: "demo://company/2/esic", status: "verified", confidence: 0.92, uploaded_at: "2026-08-01T11:20:00.000Z" }
  ]
};

let sources: TenderSource[] = [
  {
    id: 1,
    name: "CPPP eProcure",
    adapter: "cppp",
    source_type: "html",
    acquisition_mode: "public_listing_with_session_handoff",
    access_policy: "Public listings, human-controlled portal session for documents",
    document_strategy: "cache_when_public_or_operator_import",
    url: "https://eprocure.gov.in/eprocure/app",
    frequency: "daily",
    enabled: true,
    health_status: "reachable",
    last_checked_at: DEMO_NOW,
    last_success_at: DEMO_NOW,
    last_records_found: 41,
    last_error: "",
    operator_action: "Use assisted handoff when NIC issues CAPTCHA or session-bound DirectLinks.",
    notes: "Listings and provenance are preserved without solving portal challenges.",
    tender_count: 2,
    created_at: "2026-07-01T00:00:00.000Z"
  },
  {
    id: 2,
    name: "GeM Bid Plus",
    adapter: "generic_json",
    source_type: "public_index",
    acquisition_mode: "public_index",
    access_policy: "Open tender search",
    document_strategy: "direct_public_documents",
    url: "https://bidplus.gem.gov.in/all-bids",
    frequency: "daily",
    enabled: true,
    health_status: "reachable",
    last_checked_at: DEMO_NOW,
    last_success_at: DEMO_NOW,
    last_records_found: 28,
    last_error: "",
    operator_action: "",
    notes: "Stable public search pages are eligible for direct ingestion.",
    tender_count: 1,
    created_at: "2026-07-01T00:00:00.000Z"
  },
  {
    id: 3,
    name: "Maharashtra eTender",
    adapter: "generic_html",
    source_type: "html",
    acquisition_mode: "operator_import",
    access_policy: "Public listing with intermittent bot challenge",
    document_strategy: "operator_feed_with_provenance",
    url: "https://mahatenders.gov.in/nicgep/app",
    frequency: "business_daily",
    enabled: false,
    health_status: "manual_required",
    last_checked_at: DEMO_NOW,
    last_success_at: null,
    last_records_found: 0,
    last_error: "Portal challenge observed during document listing.",
    operator_action: "Use normalized operator import for this source during buyer demos.",
    notes: "Fails closed instead of bypassing login, CAPTCHA, OTP, or DSC flows.",
    tender_count: 1,
    created_at: "2026-07-01T00:00:00.000Z"
  }
];

let runs: ScraperRun[] = [
  { id: 601, source_id: 1, status: "success", records_found: 41, records_inserted: 4, error_message: "", started_at: "2026-08-28T08:30:00.000Z", finished_at: "2026-08-28T08:31:09.000Z" },
  { id: 602, source_id: 2, status: "success", records_found: 28, records_inserted: 1, error_message: "", started_at: "2026-08-28T08:35:00.000Z", finished_at: "2026-08-28T08:35:42.000Z" },
  { id: 603, source_id: 3, status: "manual_required", records_found: 0, records_inserted: 0, error_message: "Manual feed required after portal challenge.", started_at: "2026-08-28T08:40:00.000Z", finished_at: "2026-08-28T08:40:08.000Z" }
];

let reports: MatchReport[] = [];

function clone<T>(value: T): T {
  if (typeof structuredClone === "function") return structuredClone(value);
  return JSON.parse(JSON.stringify(value)) as T;
}

function splitPipe(value: string): string[] {
  return value.split("|").map((item) => item.trim()).filter(Boolean);
}

function normalize(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function companyDocuments(companyId: number): CompanyDocument[] {
  return documentsByCompany[companyId] ?? [];
}

function findTender(tenderId: number): Tender {
  const tender = tenders.find((item) => item.id === tenderId);
  if (!tender) throw new Error("Demo tender not found.");
  return tender;
}

function findCompany(companyId: number): Company {
  const company = companies.find((item) => item.id === companyId);
  if (!company) throw new Error("Demo company not found.");
  return company;
}

function findEvidenceDocument(requirement: string, documents: CompanyDocument[]): CompanyDocument | undefined {
  const requirementText = normalize(requirement);
  const aliases = [
    ["gst", "goods service"],
    ["pan", "permanent account"],
    ["epfo", "provident", "pf"],
    ["esic", "esi"],
    ["turnover", "financial", "solvency"],
    ["experience", "similar work", "completion", "performance"],
    ["affidavit", "undertaking", "blacklisting"],
    ["acceptance"],
    ["oem", "authorization", "maf"],
    ["labour", "license", "licence"]
  ];
  const matchedAliases = aliases.find((group) => group.some((token) => requirementText.includes(token))) ?? [];
  return documents.find((document) => {
    const documentText = normalize(`${document.document_type} ${document.file_name}`);
    if (matchedAliases.length) return matchedAliases.some((token) => documentText.includes(token));
    return requirementText.split(" ").filter((word) => word.length > 4).some((word) => documentText.includes(word));
  });
}

function requirementType(requirement: string): string {
  const value = normalize(requirement);
  if (value.includes("turnover") || value.includes("solvency") || value.includes("financial")) return "financial_turnover";
  if (value.includes("emd") || value.includes("tender fee")) return "emd_tender_fee";
  if (value.includes("experience") || value.includes("similar work") || value.includes("oem")) return "technical_eligibility";
  return "document_pack";
}

function buildReport(tender: Tender, company: Company): MatchReport {
  const docs = companyDocuments(company.id);
  const requirements = splitPipe(tender.required_documents).slice(0, 8);
  const evidence = requirements.map((requirement, index) => {
    const document = findEvidenceDocument(requirement, docs);
    const status = document?.status === "verified" ? "matched" : document ? "weak" : "missing";
    return {
      requirement,
      index,
      document,
      status
    };
  });
  const ready = evidence.filter((item) => item.status === "matched").length;
  const weak = evidence.filter((item) => item.status === "weak").length;
  const missing = evidence.filter((item) => item.status === "missing").length;
  const turnover = Number(company.annual_turnover_inr.replace(/[^0-9]/g, "")) || 0;
  const tenderValue = Number(tender.tender_value_inr.replace(/[^0-9]/g, "")) || 0;
  const financialFit = tenderValue ? clamp(Math.round((turnover / tenderValue) * 18), 6, 18) : 12;
  const score = clamp(54 + ready * 5 + weak * 2 - missing * 5 + Math.round(tender.data_quality_score / 10), 42, 96);
  const eligibility = score >= 80 ? "eligible" : score >= 65 ? "needs_review" : "no_go";
  const reportId = nextReportId++;
  const missingDocuments = evidence.filter((item) => item.status === "missing").map((item) => item.requirement);
  const weakDocuments = evidence.filter((item) => item.status === "weak").map((item) => item.requirement);
  const criticalBlockers = evidence.filter((item) => item.status === "missing" && item.index < 3).length;

  return {
    id: reportId,
    tender_id: tender.id,
    company_id: company.id,
    score,
    eligibility_status: eligibility,
    deadline_risk: tender.submission_deadline.includes("09-01") ? "high" : "controlled",
    missing_documents: missingDocuments.join("|"),
    weak_documents: weakDocuments.join("|"),
    strengths: [
      `${company.name} has ${company.years_experience} years of operating history`,
      company.certifications,
      `${ready} evidence items map directly to tender requirements`
    ].filter(Boolean).join("|"),
    recommendations:
      missingDocuments.length > 0
        ? `Resolve ${missingDocuments.slice(0, 3).join(", ")} before pricing review. Export the bid pack after the vault is updated.`
        : "Proceed to commercial review and export the bid pack manifest for portal submission.",
    source_provenance: `${tender.source_portal} listing ${tender.reference_number}; generated in public demo mode with deterministic rules.`,
    model_version: "demo-rules-2026.08",
    created_at: DEMO_NOW,
    score_breakdown: {
      document_coverage: clamp(ready * 5 + weak * 2, 8, 38),
      financial_fit: financialFit,
      company_profile: clamp(10 + company.years_experience, 10, 18),
      deadline_window: tender.submission_deadline.includes("09-01") ? 8 : 13,
      source_quality: clamp(Math.round(tender.data_quality_score / 8), 6, 12)
    },
    evidence_matrix: evidence.map((item) => ({
      requirement: item.requirement,
      status: item.status as "matched" | "weak" | "missing" | "unknown",
      matched_document: item.document?.file_name ?? "",
      document_status: item.document?.status ?? "",
      confidence: item.document ? Math.round(item.document.confidence * 100) : 0,
      reason: item.document
        ? `${item.document.document_type} matched by document type and filename signals.`
        : "No corresponding verified vault evidence is attached to the active company."
    })),
    score_rationale: [
      `${ready}/${requirements.length} tender evidence requirements are ready.`,
      `${missing} requirements need upload or reviewer confirmation.`,
      `Tender source coverage is ${tender.data_quality_score}%.`
    ],
    requirement_matrix: evidence.map((item) => ({
      requirement_id: `REQ-${String(item.index + 1).padStart(2, "0")}`,
      requirement_type: requirementType(item.requirement),
      requirement: item.requirement,
      source_text: item.requirement,
      source_field: "required_documents",
      severity: item.index < 3 ? "critical" : "secondary",
      status: item.status as "matched" | "weak" | "missing" | "unknown",
      threshold_inr: item.requirement.toLowerCase().includes("turnover") ? Math.round(tenderValue * 0.4) : 0,
      period: item.requirement.toLowerCase().includes("experience") ? "last 5 years" : "",
      evidence_needed: [item.requirement],
      matched_document: item.document?.file_name ?? "",
      document_status: item.document?.status ?? "",
      confidence: item.document ? Math.round(item.document.confidence * 100) : 0,
      action_required:
        item.status === "matched"
          ? "Include in bid pack manifest."
          : item.status === "weak"
            ? "Reviewer must confirm validity before final submission."
            : "Upload matching evidence or mark as not applicable with justification.",
      owner: item.status === "matched" ? "Bid desk" : "Compliance owner",
      disqualification_risk: item.status === "missing" && item.index < 3 ? "critical_blocker" : item.status === "missing" ? "secondary_gap" : item.status === "weak" ? "review_blocker" : "controlled"
    })),
    bid_plan: [
      {
        step_id: "P0-001",
        priority: missing ? "P0" : "P1",
        owner: "Compliance owner",
        status: missing ? "blocked" : "ready",
        action: missing ? `Resolve ${missingDocuments[0] ?? "missing evidence"}` : "Freeze verified evidence pack",
        reason: missing ? "A missing critical document can block technical qualification." : "Verified evidence is sufficient for bid pack assembly."
      },
      {
        step_id: "P1-002",
        priority: "P1",
        owner: "Bid manager",
        status: weak ? "needs_review" : "ready",
        action: "Review financial and deadline assumptions",
        reason: "Pricing and submission ownership remain human-controlled."
      },
      {
        step_id: "P2-003",
        priority: "P2",
        owner: "Portal operator",
        status: "ready",
        action: "Export bid pack and continue on official portal",
        reason: "TenderAI prepares evidence but does not bypass portal login, CAPTCHA, OTP, DSC, or final submit controls."
      }
    ],
    bid_pack_manifest: evidence.map((item) => ({
      requirement_id: `REQ-${String(item.index + 1).padStart(2, "0")}`,
      document_name: item.document?.file_name ?? item.requirement,
      source: item.document ? "vault" : "manual_compilation",
      readiness: item.status === "matched" ? "ready" : item.status === "weak" ? "needs_review" : "missing",
      action_required: item.status === "matched" ? "Attach from vault." : "Resolve before portal upload."
    })),
    automation_summary: {
      total_requirements: requirements.length,
      ready_requirements: ready,
      review_requirements: weak,
      missing_requirements: missing,
      critical_blockers: criticalBlockers,
      automation_confidence: clamp(72 + ready * 3 - missing * 4, 45, 94),
      estimated_prep_saved_minutes: 185,
      estimated_review_remaining_minutes: missing ? 90 : 35,
      recommended_next_step: missing ? "Update the vault for missing mandatory evidence" : "Export the bid pack for final portal handoff"
    },
    red_flags: criticalBlockers ? [`${criticalBlockers} critical evidence item(s) missing`] : [],
    monetization_signal: missing ? "document_gap_upsell" : "bid_pack_ready",
    monetization_signal_details: {
      upsell_type: missing ? "Compliance document rescue" : "Managed bid pack review",
      suggested_price_band: missing ? "INR 15k-35k" : "INR 8k-18k",
      sales_copy: missing
        ? "This bidder can move faster with a same-day document gap closure package."
        : "The bid pack is ready for a final expert review before portal submission.",
      reason: missing ? "Mandatory vault evidence is missing or weak." : "Evidence is mapped and ready for operator handoff.",
      estimated_hours_saved: 6,
      estimated_manual_review_minutes: missing ? 90 : 35,
      bid_support_revenue_opportunity: missing ? "high" : "medium"
    },
    ai_assist: {
      analysis_mode: "rules_only",
      ai_confidence: clamp(78 + ready * 2 - missing * 3, 50, 94),
      review_required: missing > 0 || weak > 0,
      llm_used: false,
      executive_summary:
        missing > 0
          ? `${company.name} is close, but ${missing} evidence item(s) must be resolved before this bid is submission-ready.`
          : `${company.name} is ready for commercial review and official portal handoff.`,
      buyer_explanation: "Demo analysis uses deterministic rules over tender fields, bidder profile, and vault metadata.",
      sales_copy: "TenderAI turns tender evidence into a reviewer-ready work order and bid pack manifest."
    },
    readiness_fingerprint: `demo-${tender.id}-${company.id}-${score}-${requirements.length}`
  };
}

reports = [
  buildReport(tenders[0], companies[0]),
  buildReport(tenders[1], companies[1])
];

function currentMetrics(): Metrics {
  const sourceCount = sources.length;
  const reachableSources = sources.filter((source) => source.health_status === "reachable").length;
  const manualSources = sources.filter((source) => !source.acquisition_mode.startsWith("public")).length;
  const blockedSources = sources.filter((source) => source.health_status.startsWith("blocked")).length;
  const avgScore = reports.length ? Math.round(reports.reduce((total, report) => total + report.score, 0) / reports.length) : 0;
  return {
    tenders: tenders.length,
    companies: companies.length,
    reports: reports.length,
    open_tenders: tenders.filter((tender) => tender.status === "open").length,
    source_count: sourceCount,
    reachable_sources: reachableSources,
    manual_sources: manualSources,
    blocked_sources: blockedSources,
    avg_match_score: avgScore,
    parser_success_rate: 88,
    document_extraction_success_rate: 76,
    average_data_quality_score: Math.round(tenders.reduce((total, tender) => total + tender.data_quality_score, 0) / Math.max(1, tenders.length)),
    enriched_tenders: tenders.filter((tender) => tender.data_quality_label === "enriched").length
  };
}

function sourcePreview(source: TenderSource): TenderListingPreview[] {
  return tenders
    .filter((tender) => tender.source_portal.toLowerCase().includes(source.name.split(" ")[0].toLowerCase()) || source.name.includes("GeM") && tender.source_portal === "GeM")
    .slice(0, 3)
    .map((tender) => ({
      source_portal: tender.source_portal,
      listing_type: "latest_tender",
      title: tender.title,
      reference_number: tender.reference_number,
      closing_date: tender.submission_deadline,
      bid_opening_date: tender.bid_opening_date,
      detail_url: tender.detail_url,
      source_url: tender.source_url
    }));
}

function sourceRunFor(source: TenderSource, inserted = 0): SourceRun {
  return {
    source_name: source.name,
    adapter: source.adapter,
    url: source.url,
    acquisition_mode: source.acquisition_mode,
    document_strategy: source.document_strategy,
    source_health: source.health_status,
    status: source.health_status === "reachable" ? "success" : "manual_required",
    records_found: source.last_records_found,
    records_inserted: inserted,
    duplicates: Math.max(0, source.last_records_found - inserted),
    sample: sourcePreview(source),
    error_message: source.last_error,
    operator_action: source.operator_action
  };
}

function demoDocumentResponse(label: string): Response {
  const body = [
    "TenderAI demo document",
    "",
    label,
    "",
    "This preview deployment is open for hackathon evaluators. It uses deterministic in-browser demo data and does not require credentials."
  ].join("\n");
  return new Response(body, {
    headers: {
      "content-type": "text/plain; charset=utf-8"
    }
  });
}

function productionReadiness(): ProductionReadiness {
  return {
    status: "market_ready",
    generated_at: DEMO_NOW,
    environment: "public Vercel demo",
    api_key_auth_required: false,
    checks: [
      {
        key: "public_demo_access",
        label: "Public reviewer access",
        status: "pass",
        detail: "The Vercel preview opens without a login wall or API key.",
        remediation: ""
      },
      {
        key: "demo_data",
        label: "Seeded demo workspace",
        status: "pass",
        detail: "Tenders, companies, reports, source probes, Copilot, and export flows are available in-browser.",
        remediation: ""
      },
      {
        key: "portal_safety",
        label: "Portal automation boundary",
        status: "pass",
        detail: "No CAPTCHA, OTP, DSC, login-wall, or final-submission automation is attempted.",
        remediation: ""
      }
    ]
  };
}

function partnerUsage(): PartnerUsageSummary {
  return {
    generated_at: DEMO_NOW,
    total_requests: 18,
    unique_buyers: 4,
    llm_assisted_requests: 0,
    avg_score: 78,
    critical_blocker_rate: 0.22,
    high_revenue_opportunities: 5,
    estimated_hours_saved: 61,
    latest_requests: reports.slice(0, 4).map((report, index) => {
      const tender = findTender(report.tender_id);
      const company = findCompany(report.company_id);
      return {
        id: index + 1,
        request_id: `demo-req-${String(index + 1).padStart(3, "0")}`,
        buyer_account_id: `buyer-${index + 1}`,
        partner_reference: tender.reference_number,
        integration_surface: index % 2 ? "embedded_widget" : "buyer_api",
        tender_reference: tender.reference_number,
        company_name: company.name,
        score: report.score,
        eligibility_status: report.eligibility_status,
        critical_blockers: report.automation_summary?.critical_blockers ?? 0,
        missing_requirements: report.automation_summary?.missing_requirements ?? 0,
        monetization_signal: report.monetization_signal,
        bid_support_revenue_opportunity: report.monetization_signal_details?.bid_support_revenue_opportunity ?? "medium",
        estimated_hours_saved: report.monetization_signal_details?.estimated_hours_saved ?? 4,
        analysis_mode: report.ai_assist?.analysis_mode ?? "rules_only",
        llm_used: Boolean(report.ai_assist?.llm_used),
        readiness_fingerprint: report.readiness_fingerprint,
        created_at: report.created_at
      };
    })
  };
}

export const demoApi = {
  metrics: async () => clone(currentMetrics()),
  productionReadiness: async () => clone(productionReadiness()),
  partnerUsage: async () => clone(partnerUsage()),
  tenders: async (params: URLSearchParams): Promise<TenderList> => {
    const query = normalize(params.get("q") ?? "");
    const location = normalize(params.get("location") ?? "");
    const category = normalize(params.get("category") ?? "");
    const limit = Number(params.get("limit") ?? 30);
    const items = tenders.filter((tender) => {
      const haystack = normalize(`${tender.title} ${tender.reference_number} ${tender.buyer_organisation} ${tender.product_category}`);
      if (query && !haystack.includes(query)) return false;
      if (location && !normalize(tender.location).includes(location)) return false;
      if (category && normalize(tender.product_category) !== category) return false;
      return true;
    });
    return clone({ total: items.length, items: items.slice(0, limit) });
  },
  enrichTenders: async (sourcePortal = "CPPP eProcure", limit = 5, onlyListingOnly = true): Promise<TenderEnrichmentRun> => {
    const candidates = tenders.filter((tender) => tender.source_portal === sourcePortal && (!onlyListingOnly || tender.data_quality_label === "listing_only")).slice(0, limit);
    candidates.forEach((tender) => {
      tender.data_quality_label = "enriched";
      tender.data_quality_score = Math.max(tender.data_quality_score, 82);
      tender.extraction_confidence = Math.max(tender.extraction_confidence, 0.86);
      tender.missing_core_fields = "";
      tender.document_cache_status = tender.document_cache_status === "unavailable" ? "partial" : tender.document_cache_status;
    });
    return clone({
      source_portal: sourcePortal,
      requested: candidates.length,
      enriched: candidates.length,
      already_enriched: tenders.filter((tender) => tender.source_portal === sourcePortal && tender.data_quality_label === "enriched").length - candidates.length,
      handoff_required: 0,
      failed: 0,
      items: candidates.map((tender) => ({
        tender_id: tender.id,
        reference_number: tender.reference_number,
        title: tender.title,
        status: "enriched",
        data_quality_score: tender.data_quality_score,
        message: "Demo enrichment completed from cached public listing fields."
      }))
    });
  },
  refreshTenderDetail: async (tenderId: number): Promise<Tender> => {
    const tender = findTender(tenderId);
    tender.data_quality_label = "enriched";
    tender.data_quality_score = Math.max(tender.data_quality_score, 86);
    tender.extraction_confidence = Math.max(tender.extraction_confidence, 0.9);
    tender.missing_core_fields = "";
    tender.document_cache_status = tender.document_cache_status === "unavailable" ? "partial" : tender.document_cache_status;
    return clone(tender);
  },
  downloadTenderDocument: async (tenderId: number, documentIndex: number) => {
    const tender = findTender(tenderId);
    const documentName = splitPipe(tender.document_names)[documentIndex] ?? `Document ${documentIndex + 1}`;
    return demoDocumentResponse(`${tender.reference_number} - ${documentName}`);
  },
  extractTenderDocumentClauses: async (tenderId: number, documentIndex: number): Promise<TenderDocumentClauseRun> => {
    const tender = findTender(tenderId);
    const documentName = splitPipe(tender.document_names)[documentIndex] ?? `Document ${documentIndex + 1}`;
    const requirements = splitPipe(tender.required_documents).slice(0, 4);
    return clone({
      tender_id: tender.id,
      document_index: documentIndex,
      document_name: documentName,
      media_type: "application/pdf",
      pages_extracted: 12,
      clauses_found: requirements.length,
      requirements_added: requirements.length,
      extraction_status: "clauses_extracted",
      message: "Demo clause extraction completed.",
      clauses: requirements.map((requirement, index) => ({
        clause_id: `CLAUSE-${documentIndex + 1}-${index + 1}`,
        requirement_type: requirementType(requirement),
        label: requirement,
        source_text: requirement,
        source_document: documentName,
        page_reference: `p.${index + 4}`,
        severity: index < 2 ? "critical" : "secondary",
        canonical_document: requirement,
        threshold_inr: requirement.toLowerCase().includes("turnover") ? 40000000 : 0,
        period: requirement.toLowerCase().includes("experience") ? "last 5 years" : "",
        confidence: 0.86,
        evidence_needed: [requirement]
      }))
    });
  },
  importTenderDocuments: async (tenderId: number, files: File[]): Promise<TenderDocumentImport> => {
    const tender = findTender(tenderId);
    const names = files.map((file) => file.name);
    tender.documents_cached = (tender.documents_cached ?? 0) + names.length;
    tender.document_cache_status = "ready";
    return clone({
      tender_id: tenderId,
      cached: names.length,
      rejected: 0,
      cached_document_names: names,
      items: names.map((fileName) => ({
        file_name: fileName,
        status: "cached",
        message: "Demo file accepted into the local preview cache."
      }))
    });
  },
  companies: async () => clone(companies),
  createCompany: async (payload: CompanyCreate): Promise<Company> => {
    const company: Company = {
      id: nextCompanyId++,
      tenant_id: 1,
      name: payload.name,
      legal_name: payload.legal_name ?? payload.name,
      industry: payload.industry ?? "General bidder",
      location: payload.location ?? "",
      gstin: payload.gstin ?? "",
      pan: payload.pan ?? "",
      annual_turnover_inr: payload.annual_turnover_inr ?? "0",
      years_experience: payload.years_experience ?? 0,
      capabilities: payload.capabilities ?? "",
      certifications: payload.certifications ?? ""
    };
    companies = [...companies, company];
    documentsByCompany[company.id] = [];
    return clone(company);
  },
  deleteCompany: async (companyId: number, confirmName: string): Promise<CompanyDeletion> => {
    const company = findCompany(companyId);
    if (confirmName !== company.name) throw new Error("Type the company name to confirm deletion.");
    const documentsDeleted = companyDocuments(companyId).length;
    const reportsDeleted = reports.filter((report) => report.company_id === companyId).length;
    companies = companies.filter((item) => item.id !== companyId);
    reports = reports.filter((report) => report.company_id !== companyId);
    delete documentsByCompany[companyId];
    return clone({
      company_id: companyId,
      company_name: company.name,
      documents_deleted: documentsDeleted,
      reports_deleted: reportsDeleted,
      workspaces_detached: 0,
      files_deleted: documentsDeleted,
      files_retained: 0
    });
  },
  documents: async (companyId: number) => clone(companyDocuments(companyId)),
  addDocument: async (companyId: number, payload: CompanyDocumentCreate): Promise<CompanyDocument> => {
    findCompany(companyId);
    const document: CompanyDocument = {
      id: nextDocumentId++,
      company_id: companyId,
      document_type: payload.document_type,
      file_name: payload.file_name,
      storage_path: "",
      status: payload.status ?? "verified",
      confidence: payload.confidence ?? 0.9,
      uploaded_at: DEMO_NOW
    };
    documentsByCompany[companyId] = [...companyDocuments(companyId), document];
    return clone(document);
  },
  uploadDocument: async (
    companyId: number,
    payload: { document_type: string; status: string; confidence: number; file: File }
  ): Promise<CompanyDocument> => {
    findCompany(companyId);
    const document: CompanyDocument = {
      id: nextDocumentId++,
      company_id: companyId,
      document_type: payload.document_type,
      file_name: payload.file.name,
      storage_path: `demo://company/${companyId}/${payload.file.name}`,
      status: payload.status,
      confidence: payload.confidence,
      uploaded_at: DEMO_NOW
    };
    documentsByCompany[companyId] = [...companyDocuments(companyId), document];
    return clone(document);
  },
  downloadCompanyDocument: async (companyId: number, documentId: number) => {
    const document = companyDocuments(companyId).find((item) => item.id === documentId);
    if (!document) throw new Error("Demo document not found.");
    return demoDocumentResponse(`${document.document_type} - ${document.file_name}`);
  },
  validateCompanyDocument: async (companyId: number, documentId: number): Promise<CompanyDocumentValidation> => {
    const document = companyDocuments(companyId).find((item) => item.id === documentId);
    if (!document) throw new Error("Demo document not found.");
    const filenameScore = document.file_name ? 91 : 20;
    const contentScore = document.storage_path ? 88 : 45;
    const verdict = contentScore >= 80 ? "matched" : "filename_match";
    document.status = verdict === "matched" ? "verified" : "needs_review";
    document.confidence = verdict === "matched" ? Math.max(document.confidence, 0.9) : document.confidence;
    return clone({
      document_id: document.id,
      document_type: document.document_type,
      file_name: document.file_name,
      expected_type: document.document_type,
      detected_type: document.document_type,
      verdict,
      confidence: verdict === "matched" ? 90 : 72,
      filename_score: filenameScore,
      content_score: contentScore,
      signals: ["document type keyword", "filename match", "preview text available"],
      warnings: verdict === "matched" ? [] : ["No uploaded file text is available in metadata-only mode."],
      extracted_text_preview: `${document.document_type} evidence for TenderAI public demo workspace.`,
      updated_status: document.status
    });
  },
  updateDocument: async (companyId: number, documentId: number, payload: CompanyDocumentUpdate): Promise<CompanyDocument> => {
    const documents = companyDocuments(companyId);
    const index = documents.findIndex((item) => item.id === documentId);
    if (index < 0) throw new Error("Demo document not found.");
    const updated = { ...documents[index], ...payload };
    documentsByCompany[companyId] = documents.map((document) => (document.id === documentId ? updated : document));
    return clone(updated);
  },
  reports: async () => clone(reports),
  shortlist: async (companyId: number, limit = 25): Promise<TenderShortlist> => {
    const company = findCompany(companyId);
    const items = tenders.slice(0, limit).map((tender, index) => {
      const report = buildReport(tender, company);
      nextReportId--;
      return {
        tender_id: tender.id,
        reference_number: tender.reference_number,
        title: tender.title,
        buyer_organisation: tender.buyer_organisation,
        submission_deadline: tender.submission_deadline,
        score: report.score,
        eligibility_status: report.eligibility_status,
        deadline_risk: report.deadline_risk,
        data_quality_score: tender.data_quality_score,
        automation_confidence: report.automation_summary?.automation_confidence ?? 0,
        critical_blockers: report.automation_summary?.critical_blockers ?? 0,
        ready_requirements: report.automation_summary?.ready_requirements ?? 0,
        missing_requirements: report.automation_summary?.missing_requirements ?? 0,
        recommended_next_step: report.automation_summary?.recommended_next_step ?? "Review tender",
        monetization_signal: index === 0 ? report.monetization_signal : "bid_screening",
        red_flags: report.red_flags
      };
    });
    const goCount = items.filter((item) => item.score >= 80).length;
    const reviewCount = items.filter((item) => item.score >= 65 && item.score < 80).length;
    return clone({
      company_id: company.id,
      company_name: company.name,
      generated_at: DEMO_NOW,
      total_considered: tenders.length,
      go_count: goCount,
      review_count: reviewCount,
      no_go_count: items.length - goCount - reviewCount,
      items
    });
  },
  documentGaps: async (companyId: number): Promise<DocumentGapAnalytics> => {
    const company = findCompany(companyId);
    const docs = companyDocuments(companyId);
    const allRequirements = tenders.flatMap((tender) => splitPipe(tender.required_documents));
    const gaps = allRequirements.filter((requirement) => !findEvidenceDocument(requirement, docs));
    const uniqueGaps = Array.from(new Set(gaps.map((gap) => gap.replace(/^Minimum /, "")))).slice(0, 6);
    return clone({
      company_id: company.id,
      company_name: company.name,
      generated_at: DEMO_NOW,
      tenders_analyzed: tenders.length,
      vault_documents: docs.length,
      verified_documents: docs.filter((document) => document.status === "verified").length,
      expired_or_review_documents: docs.filter((document) => document.status !== "verified").length,
      top_gaps: uniqueGaps.map((evidence, index) => ({
        evidence,
        missing_count: Math.max(1, gaps.filter((gap) => normalize(gap).includes(normalize(evidence).split(" ")[0])).length),
        weak_count: index % 2,
        critical_blocker_count: index < 2 ? 1 : 0,
        affected_tender_ids: tenders.slice(0, 2).map((tender) => tender.id),
        affected_references: tenders.slice(0, 2).map((tender) => tender.reference_number),
        recommended_action: `Upload or verify ${evidence}.`,
        monetization_signal: "document_gap_upsell"
      })),
      recommended_bundle: uniqueGaps.length ? "Compliance document rescue bundle" : "Final bid pack review"
    });
  },
  reportBrief: async (reportId: number) => {
    const report = reports.find((item) => item.id === reportId) ?? reports[0];
    const tender = findTender(report.tender_id);
    const company = findCompany(report.company_id);
    return [
      `# TenderAI Readiness Brief ${report.id}`,
      "",
      `Tender: ${tender.title}`,
      `Company: ${company.name}`,
      `Score: ${report.score}`,
      `Status: ${report.eligibility_status}`,
      "",
      "## Recommendations",
      report.recommendations,
      "",
      "## Provenance",
      report.source_provenance
    ].join("\n");
  },
  promptContract: async (): Promise<PromptContract> => clone({
    prompt_version: "demo-2026.08",
    system_prompt: "Use only tender fields, bidder profile, and vault evidence. Never invent missing evidence.",
    master_prompt: "Generate bid-readiness analysis with evidence mapping, risk status, and next actions."
  }),
  portalHandoff: async (tenderId: number, companyId: number): Promise<PortalHandoffPackage> => {
    const tender = findTender(tenderId);
    const company = findCompany(companyId);
    const report = buildReport(tender, company);
    nextReportId--;
    return clone({
      prompt_version: "demo-2026.08",
      executive_summary: {
        bid_confidence_score: report.score,
        go_no_go: report.score >= 80 ? "Go" : report.score >= 65 ? "Review" : "No-Go",
        rationale: report.ai_assist?.executive_summary ?? report.recommendations
      },
      compliance_matrix: report.requirement_matrix.map((item) => ({
        requirement_id: item.requirement_id,
        requirement_type: requirementType(item.requirement) as PortalHandoffPackage["compliance_matrix"][number]["requirement_type"],
        source_text_verbatim: item.source_text,
        page_reference: "demo listing",
        severity_level: item.severity === "critical" ? "Critical" : "Secondary"
      })),
      bid_readiness_gap_matrix: report.requirement_matrix.map((item) => ({
        requirement_id: item.requirement_id,
        required_evidence: item.requirement,
        vault_status: item.status === "matched" ? "matched" : item.status === "weak" ? "weak" : "missing",
        mapped_vault_file: item.matched_document,
        action_required: item.action_required,
        disqualification_risk: item.severity === "critical" ? "Critical" : "Secondary"
      })),
      compliance_mapping: report.requirement_matrix.map((item) => ({
        requirement_id: item.requirement_id,
        tender_clause_code: item.requirement_id,
        vault_file: item.matched_document,
        provenance: `${tender.source_portal} ${tender.reference_number}`,
        verification_status: item.status === "matched" ? "verified_metadata" : item.status === "weak" ? "needs_human_review" : "missing"
      })),
      portal_handoff_package: {
        manifest: report.bid_pack_manifest.map((item) => ({
          requirement_id: item.requirement_id,
          document_name: item.document_name,
          source: item.source === "vault" ? "vault" : "manual_compilation",
          upload_readiness: item.readiness
        })),
        prefilled_form_metadata: {
          bidder_name: company.legal_name || company.name,
          tender_reference: tender.reference_number,
          gstin: company.gstin,
          pan: company.pan
        },
        final_compliance_verification_report: "Generated from open TenderAI demo data. Human portal submission remains required.",
        portal_handoff_constraints: [
          "Do not bypass CAPTCHA, OTP, DSC, login walls, or session locks.",
          "Do not auto-submit bids without explicit authorized human approval."
        ]
      },
      anomalies_risks: report.red_flags
    });
  },
  draftRfpResponse: async (
    tenderId: number,
    companyId: number,
    question: string,
    tone: RfpResponseDraft["tone"]
  ): Promise<RfpResponseDraft> => {
    const tender = findTender(tenderId);
    const company = findCompany(companyId);
    return clone({
      tender_id: tender.id,
      company_id: company.id,
      question,
      tone,
      draft:
        `${company.legal_name || company.name} proposes a structured delivery approach for ${tender.product_category || tender.title}. ` +
        `Our team will mobilize an accountable site lead, maintain statutory compliance evidence, track SLA and safety observations weekly, and submit completion documentation mapped to ${tender.reference_number}. ` +
        "The final response should be reviewed by the bid manager before upload to the official portal.",
      evidence_used: companyDocuments(company.id).slice(0, 4).map((document) => `${document.document_type}: ${document.file_name}`),
      assumptions: ["This draft is generated from the public demo workspace and should be reviewed before submission."],
      follow_up_actions: ["Verify tender-specific quantities and commercial terms.", "Attach current statutory evidence from the vault.", "Complete final portal submission manually."],
      confidence: 84
    });
  },
  askCopilot: async (tenderId: number, companyId: number, question: string): Promise<BidCopilotResponse> => {
    const tender = findTender(tenderId);
    const company = findCompany(companyId);
    const report = buildReport(tender, company);
    nextReportId--;
    const missing = report.automation_summary?.missing_requirements ?? 0;
    const answer = missing
      ? `${company.name} can pursue this bid, but the current pack is not submission-ready. Resolve ${report.missing_documents.split("|").filter(Boolean).slice(0, 2).join(", ") || "the missing evidence"} before commercial approval.`
      : `${company.name} is a strong fit for this tender. The next step is commercial review, then export the bid pack for human-controlled portal submission.`;
    return clone({
      tender_id: tender.id,
      company_id: company.id,
      question,
      answer,
      confidence: report.ai_assist?.ai_confidence ?? 82,
      analysis_mode: "grounded_rules",
      llm_used: false,
      review_required: missing > 0,
      evidence: [
        { source_type: "tender", label: tender.reference_number, detail: `${tender.data_quality_score}% source coverage from ${tender.source_portal}.`, status: "positive" },
        { source_type: "company", label: company.name, detail: `${company.years_experience} years experience and ${company.certifications || "no listed certifications"}.`, status: "positive" },
        { source_type: "vault", label: "Document vault", detail: `${report.automation_summary?.ready_requirements ?? 0} ready, ${missing} missing.`, status: missing ? "risk" : "positive" },
        { source_type: "deadline", label: tender.submission_deadline, detail: `Deadline risk is ${report.deadline_risk}.`, status: report.deadline_risk === "high" ? "watch" : "neutral" }
      ],
      recommended_actions: report.bid_plan.map((item) => item.action),
      suggested_questions: ["Which document should we fix first?", "What is the portal handoff plan?", "Can you draft the technical response?", "What should the reviewer verify?"]
    });
  },
  scraperRuns: async () => clone(runs),
  sources: async () => clone(sources),
  syncSources: async () => {
    sources = sources.map((source) => ({ ...source, last_checked_at: DEMO_NOW }));
    return clone(sources);
  },
  probeSources: async (): Promise<SourceRun[]> => clone(sources.map((source, index) => sourceRunFor(source, index === 0 ? 2 : index === 1 ? 1 : 0))),
  dryRunSource: async (source: TenderSource, maxRecords = 100): Promise<SourceRun> => clone({
    ...sourceRunFor(source, Math.min(maxRecords, source.last_records_found)),
    records_found: Math.min(maxRecords, source.last_records_found)
  }),
  ingestSources: async (): Promise<SourceRun[]> => {
    const results = sources.map((source, index) => sourceRunFor(source, source.enabled ? index + 1 : 0));
    runs = [
      {
        id: nextRunId++,
        source_id: null,
        status: "success",
        records_found: results.reduce((total, result) => total + result.records_found, 0),
        records_inserted: results.reduce((total, result) => total + result.records_inserted, 0),
        error_message: "",
        started_at: DEMO_NOW,
        finished_at: DEMO_NOW
      },
      ...runs
    ];
    return clone(results);
  },
  importTenders: async (payload: TenderImportRequest): Promise<SourceRun> => {
    const insertedTenders = payload.records.map((record) => {
      const tender: Tender = {
        id: nextTenderId++,
        source_portal: payload.source_name,
        tender_id: record.reference_number || `OP-${nextTenderId}`,
        reference_number: record.reference_number || `OP-${nextTenderId}`,
        title: record.title,
        buyer_organisation: "Operator feed buyer",
        buyer_department: "",
        tender_type: "Open Tender",
        tender_category: "Works",
        product_category: "Operator import",
        work_description: record.title,
        location: "India",
        pincode: "",
        tender_value_inr: "0",
        emd_amount_inr: "0",
        tender_fee_inr: "0",
        published_date: "",
        submission_deadline: record.closing_date ?? "",
        bid_opening_date: record.bid_opening_date ?? "",
        period_of_work_days: "",
        required_documents: "GST registration|PAN card|Experience certificate",
        document_names: "",
        document_links: "",
        detail_url: record.detail_url ?? payload.source_url,
        source_url: record.source_url ?? payload.source_url,
        status: "open",
        extraction_confidence: 0.55,
        data_quality_score: 52,
        data_quality_label: "listing_only",
        missing_core_fields: "buyer_organisation|documents|tender_value",
        document_cache_status: "unavailable",
        documents_cached: 0,
        documents_total: 0
      };
      return tender;
    });
    tenders = [...insertedTenders, ...tenders];
    const result: SourceRun = {
      source_name: payload.source_name,
      adapter: "operator_import",
      url: payload.source_url,
      acquisition_mode: "operator_import",
      document_strategy: "operator_feed_with_provenance",
      source_health: "manual_required",
      status: "success",
      records_found: payload.records.length,
      records_inserted: payload.records.length,
      duplicates: 0,
      sample: insertedTenders.slice(0, 3).map((tender) => ({
        source_portal: tender.source_portal,
        listing_type: "operator_import",
        title: tender.title,
        reference_number: tender.reference_number,
        closing_date: tender.submission_deadline,
        bid_opening_date: tender.bid_opening_date,
        detail_url: tender.detail_url,
        source_url: tender.source_url
      })),
      error_message: "",
      operator_action: "Review imported tender fields, run detail extraction, then check match."
    };
    runs = [{ id: nextRunId++, source_id: null, status: "success", records_found: payload.records.length, records_inserted: payload.records.length, error_message: "", started_at: DEMO_NOW, finished_at: DEMO_NOW }, ...runs];
    return clone(result);
  },
  checkMatch: async (tenderId: number, companyId: number): Promise<MatchReport> => {
    const report = buildReport(findTender(tenderId), findCompany(companyId));
    reports = [report, ...reports.filter((item) => item.id !== report.id)];
    return clone(report);
  },
  ingestSample: async (): Promise<ScraperRun> => {
    const run: ScraperRun = {
      id: nextRunId++,
      source_id: 1,
      status: "success",
      records_found: tenders.length,
      records_inserted: 0,
      error_message: "Demo workspace already seeded.",
      started_at: DEMO_NOW,
      finished_at: DEMO_NOW
    };
    runs = [run, ...runs];
    return clone(run);
  }
};
