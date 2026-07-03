import type { Company, CompanyDocument, CompanyDocumentUpdate, MatchReport, Metrics, ScraperRun, Tender, TenderList } from "../types";

const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    },
    ...init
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

export const api = {
  metrics: () => request<Metrics>("/api/admin/metrics"),
  tenders: (params: URLSearchParams) => request<TenderList>(`/api/tenders?${params.toString()}`),
  refreshTenderDetail: (tenderId: number) =>
    request<Tender>(`/api/tenders/${tenderId}/refresh-detail`, {
      method: "POST",
      body: JSON.stringify({})
    }),
  downloadTenderDocument: async (tenderId: number, documentIndex: number) => {
    const response = await fetch(`${API_URL}/api/tenders/${tenderId}/documents/${documentIndex}/download`);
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
  companies: () => request<Company[]>("/api/companies"),
  documents: (companyId: number) => request<CompanyDocument[]>(`/api/companies/${companyId}/documents`),
  updateDocument: (companyId: number, documentId: number, payload: CompanyDocumentUpdate) =>
    request<CompanyDocument>(`/api/companies/${companyId}/documents/${documentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload)
    }),
  reports: () => request<MatchReport[]>("/api/reports"),
  scraperRuns: () => request<ScraperRun[]>("/api/admin/scraper-runs"),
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
