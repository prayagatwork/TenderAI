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
  SourceRun,
  ScraperRun,
  Tender,
  TenderDocumentClauseRun,
  TenderDocumentImport,
  TenderEnrichmentRun,
  TenderImportRequest,
  TenderList,
  TenderShortlist,
  TenderSource
} from "../types";
import { demoApi } from "./demoApi";

const DEFAULT_API_URL = "http://localhost:8000";
const configuredApiUrl = import.meta.env.VITE_API_URL;
const runtimeHostname = typeof window === "undefined" ? "" : window.location.hostname;
const isLocalRuntime = runtimeHostname === "" || runtimeHostname === "localhost" || runtimeHostname === "127.0.0.1" || runtimeHostname === "0.0.0.0";
const useDemoApi = !configuredApiUrl && !isLocalRuntime;
let accessToken = "";

function resolveApiUrl(rawValue: string | undefined): string {
  const value = rawValue || DEFAULT_API_URL;
  try {
    const url = new URL(value, window.location.origin);
    if (!["http:", "https:"].includes(url.protocol)) {
      return DEFAULT_API_URL;
    }
    const path = url.pathname === "/" ? "" : url.pathname.replace(/\/$/, "");
    return `${url.origin}${path}`;
  } catch {
    return DEFAULT_API_URL;
  }
}

const API_URL = resolveApiUrl(configuredApiUrl);

function requestId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `web-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function setAccessToken(token: string | null | undefined): void {
  // Tokens remain in memory only. The host SSO integration is responsible for
  // rotation; this module never reads browser storage or build-time secrets.
  accessToken = (token || "").trim();
}

function authorizedHeaders(input?: HeadersInit): Headers {
  const headers = new Headers(input);
  headers.set("X-Request-ID", requestId());
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  return headers;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = authorizedHeaders(init?.headers);
  if (!(init?.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers
  });
  if (!response.ok) {
    const message = await response.text();
    let detail = message;
    try {
      const parsed = JSON.parse(message) as { detail?: string };
      detail = parsed.detail || message;
    } catch {
      detail = message;
    }
    throw new Error(detail || `Request failed with ${response.status}`);
  }
  return response.json() as Promise<T>;
}

const liveApi = {
  metrics: () => request<Metrics>("/api/admin/metrics"),
  productionReadiness: () => request<ProductionReadiness>("/api/admin/production-readiness"),
  partnerUsage: () => request<PartnerUsageSummary>("/api/admin/partner-usage"),
  tenders: (params: URLSearchParams) => request<TenderList>(`/api/tenders?${params.toString()}`),
  enrichTenders: (sourcePortal = "CPPP eProcure", limit = 5, onlyListingOnly = true) =>
    request<TenderEnrichmentRun>("/api/tenders/enrich", {
      method: "POST",
      body: JSON.stringify({
        source_portal: sourcePortal,
        limit,
        only_listing_only: onlyListingOnly
      })
    }),
  refreshTenderDetail: (tenderId: number) =>
    request<Tender>(`/api/tenders/${tenderId}/refresh-detail`, {
      method: "POST",
      body: JSON.stringify({})
    }),
  downloadTenderDocument: async (tenderId: number, documentIndex: number) => {
    const response = await fetch(`${API_URL}/api/tenders/${tenderId}/documents/${documentIndex}/download`, {
      headers: authorizedHeaders()
    });
    if (!response.ok) {
      const message = await response.text();
      let detail = message;
      try {
        const parsed = JSON.parse(message) as { detail?: string };
        detail = parsed.detail || message;
      } catch {
        detail = message;
      }
      throw new Error(detail || `Document download failed with ${response.status}`);
    }
    return response;
  },
  extractTenderDocumentClauses: (tenderId: number, documentIndex: number) =>
    request<TenderDocumentClauseRun>(`/api/tenders/${tenderId}/documents/${documentIndex}/extract-clauses`, {
      method: "POST",
      body: JSON.stringify({})
    }),
  importTenderDocuments: (tenderId: number, files: File[]) => {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    return request<TenderDocumentImport>(`/api/tenders/${tenderId}/documents/import`, {
      method: "POST",
      body: form
    });
  },
  companies: () => request<Company[]>("/api/companies"),
  createCompany: (payload: CompanyCreate) =>
    request<Company>("/api/companies", {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  deleteCompany: (companyId: number, confirmName: string) =>
    request<CompanyDeletion>(`/api/admin/companies/${companyId}`, {
      method: "DELETE",
      body: JSON.stringify({ confirm_name: confirmName })
    }),
  documents: (companyId: number) => request<CompanyDocument[]>(`/api/companies/${companyId}/documents`),
  addDocument: (companyId: number, payload: CompanyDocumentCreate) =>
    request<CompanyDocument>(`/api/companies/${companyId}/documents`, {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  uploadDocument: async (
    companyId: number,
    payload: { document_type: string; status: string; confidence: number; file: File }
  ) => {
    const form = new FormData();
    form.set("document_type", payload.document_type);
    form.set("status", payload.status);
    form.set("confidence", String(payload.confidence));
    form.set("file", payload.file);
    const response = await fetch(`${API_URL}/api/companies/${companyId}/documents/upload`, {
      method: "POST",
      body: form,
      headers: authorizedHeaders()
    });
    if (!response.ok) {
      const message = await response.text();
      let detail = message;
      try {
        const parsed = JSON.parse(message) as { detail?: string };
        detail = parsed.detail || message;
      } catch {
        detail = message;
      }
      throw new Error(detail || `Document upload failed with ${response.status}`);
    }
    return response.json() as Promise<CompanyDocument>;
  },
  downloadCompanyDocument: async (companyId: number, documentId: number) => {
    const response = await fetch(`${API_URL}/api/companies/${companyId}/documents/${documentId}/download`, {
      headers: authorizedHeaders()
    });
    if (!response.ok) {
      const message = await response.text();
      let detail = message;
      try {
        const parsed = JSON.parse(message) as { detail?: string };
        detail = parsed.detail || message;
      } catch {
        detail = message;
      }
      throw new Error(detail || `Document download failed with ${response.status}`);
    }
    return response;
  },
  validateCompanyDocument: (companyId: number, documentId: number) =>
    request<CompanyDocumentValidation>(`/api/companies/${companyId}/documents/${documentId}/validate`, {
      method: "POST",
      body: JSON.stringify({})
    }),
  updateDocument: (companyId: number, documentId: number, payload: CompanyDocumentUpdate) =>
    request<CompanyDocument>(`/api/companies/${companyId}/documents/${documentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload)
    }),
  reports: () => request<MatchReport[]>("/api/reports"),
  shortlist: (companyId: number, limit = 25) => request<TenderShortlist>(`/api/reports/shortlist/${companyId}?limit=${limit}`),
  documentGaps: (companyId: number, limit = 50) => request<DocumentGapAnalytics>(`/api/reports/document-gaps/${companyId}?limit=${limit}`),
  reportBrief: async (reportId: number) => {
    const response = await fetch(`${API_URL}/api/reports/${reportId}/brief.md`, {
      headers: authorizedHeaders()
    });
    if (!response.ok) {
      throw new Error(`Report brief export failed with ${response.status}`);
    }
    return response.text();
  },
  promptContract: () => request<PromptContract>("/api/reports/prompt-contract"),
  portalHandoff: (tenderId: number, companyId: number) =>
    request<PortalHandoffPackage>("/api/reports/portal-handoff", {
      method: "POST",
      body: JSON.stringify({ tender_id: tenderId, company_id: companyId })
    }),
  draftRfpResponse: (tenderId: number, companyId: number, question: string, tone: RfpResponseDraft["tone"]) =>
    request<RfpResponseDraft>("/api/reports/rfp-response-draft", {
      method: "POST",
      body: JSON.stringify({ tender_id: tenderId, company_id: companyId, question, tone })
    }),
  askCopilot: (tenderId: number, companyId: number, question: string) =>
    request<BidCopilotResponse>("/api/reports/copilot", {
      method: "POST",
      body: JSON.stringify({ tender_id: tenderId, company_id: companyId, question })
    }),
  scraperRuns: () => request<ScraperRun[]>("/api/admin/scraper-runs"),
  sources: () => request<TenderSource[]>("/api/admin/sources"),
  syncSources: () =>
    request<TenderSource[]>("/api/admin/sources/sync", {
      method: "POST",
      body: JSON.stringify({})
    }),
  probeSources: (sourceNames: string[] = [], maxRecordsPerSource = 50, includeDisabled = true) =>
    request<SourceRun[]>("/api/admin/sources/probe", {
      method: "POST",
      body: JSON.stringify({
        source_names: sourceNames,
        max_records_per_source: maxRecordsPerSource,
        include_disabled: includeDisabled
      })
    }),
  dryRunSource: (source: TenderSource, maxRecords = 100) =>
    request<SourceRun>("/api/admin/sources/dry-run", {
      method: "POST",
      body: JSON.stringify({
        name: source.name,
        adapter: source.adapter,
        url: source.url,
        max_records: maxRecords
      })
    }),
  ingestSources: (sourceNames: string[] = [], maxRecordsPerSource = 100) =>
    request<SourceRun[]>("/api/admin/ingest/sources", {
      method: "POST",
      body: JSON.stringify({
        source_names: sourceNames,
        max_records_per_source: maxRecordsPerSource
      })
    }),
  importTenders: (payload: TenderImportRequest) =>
    request<SourceRun>("/api/admin/ingest/import", {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  checkMatch: (tenderId: number, companyId: number) =>
    request<MatchReport>("/api/reports/check-match", {
      method: "POST",
      body: JSON.stringify({ tender_id: tenderId, company_id: companyId })
    }),
  ingestSample: () =>
    request<ScraperRun>("/api/admin/ingest/sample", {
      method: "POST",
      body: JSON.stringify({})
    })
};

export const api: typeof liveApi = useDemoApi ? demoApi : liveApi;
