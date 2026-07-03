import {
  Activity,
  AlertTriangle,
  BadgeIndianRupee,
  Building2,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  Database,
  ExternalLink,
  FileCheck2,
  FileSearch,
  Gauge,
  Link2,
  LockKeyhole,
  MapPin,
  PackageCheck,
  Pencil,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Save,
  SlidersHorizontal,
  UploadCloud
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./lib/api";
import {
  getTenderDocument,
  listCachedTenderDocumentIndexes,
  openCachedTenderDocument,
  putTenderDocument,
  tenderDocumentCacheKey
} from "./lib/documentCache";
import { inr, splitPipe, statusLabel } from "./lib/format";
import type { Company, CompanyDocument, CompanyDocumentUpdate, MatchReport, Metrics, ScraperRun, Tender } from "./types";
import "./styles/app.css";

type Tab = "command" | "detail" | "vault" | "reports" | "admin";

const emptyMetrics: Metrics = {
  tenders: 0,
  companies: 0,
  reports: 0,
  open_tenders: 0,
  avg_match_score: 0,
  parser_success_rate: 0,
  document_extraction_success_rate: 0
};

function App() {
  const [tab, setTab] = useState<Tab>("command");
  const [metrics, setMetrics] = useState<Metrics>(emptyMetrics);
  const [tenders, setTenders] = useState<Tender[]>([]);
  const [totalTenders, setTotalTenders] = useState(0);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [documents, setDocuments] = useState<CompanyDocument[]>([]);
  const [reports, setReports] = useState<MatchReport[]>([]);
  const [runs, setRuns] = useState<ScraperRun[]>([]);
  const [selectedTenderId, setSelectedTenderId] = useState<number | null>(null);
  const [selectedCompanyId, setSelectedCompanyId] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [location, setLocation] = useState("");
  const [category, setCategory] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refreshingDetail, setRefreshingDetail] = useState(false);
  const [error, setError] = useState("");

  const selectedTender = tenders.find((item) => item.id === selectedTenderId) ?? tenders[0];
  const selectedCompany = companies.find((item) => item.id === selectedCompanyId) ?? companies[0];
  const latestReport = reports.find((report) => report.tender_id === selectedTender?.id && report.company_id === selectedCompany?.id) ?? reports[0];

  async function loadAll() {
    setError("");
    setLoading(true);
    try {
      const params = new URLSearchParams({ limit: "30" });
      if (query) params.set("q", query);
      if (location) params.set("location", location);
      if (category) params.set("category", category);
      const [metricData, tenderData, companyData, reportData, runData] = await Promise.all([
        api.metrics(),
        api.tenders(params),
        api.companies(),
        api.reports(),
        api.scraperRuns()
      ]);
      setMetrics(metricData);
      setTenders(tenderData.items);
      setTotalTenders(tenderData.total);
      setCompanies(companyData);
      setReports(reportData);
      setRuns(runData);
      if (!selectedTenderId && tenderData.items.length) setSelectedTenderId(tenderData.items[0].id);
      if (!selectedCompanyId && companyData.length) setSelectedCompanyId(companyData[0].id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load platform data");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    if (!selectedCompany?.id) return;
    api.documents(selectedCompany.id).then(setDocuments).catch(() => setDocuments([]));
  }, [selectedCompany?.id]);

  async function runMatchCheck() {
    if (!selectedTender || !selectedCompany) return;
    setBusy(true);
    setError("");
    try {
      const report = await api.checkMatch(selectedTender.id, selectedCompany.id);
      setReports((current) => [report, ...current.filter((item) => item.id !== report.id)]);
      setTab("reports");
      const metricData = await api.metrics();
      setMetrics(metricData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Match check failed");
    } finally {
      setBusy(false);
    }
  }

  async function ingestSample() {
    setBusy(true);
    setError("");
    try {
      await api.ingestSample();
      await loadAll();
      setTab("admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ingestion failed");
    } finally {
      setBusy(false);
    }
  }

  async function refreshSelectedTenderDetail() {
    if (!selectedTender) return undefined;
    setRefreshingDetail(true);
    setError("");
    try {
      const updated = await api.refreshTenderDetail(selectedTender.id);
      setTenders((current) => current.map((tender) => (tender.id === updated.id ? updated : tender)));
      setSelectedTenderId(updated.id);
      return updated;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Detail extraction failed");
      return undefined;
    } finally {
      setRefreshingDetail(false);
    }
  }

  const categories = useMemo(() => Array.from(new Set(tenders.map((item) => item.product_category).filter(Boolean))).slice(0, 8), [tenders]);

  return (
    <main className="shell">
      <aside className="sidebar" aria-label="Primary">
        <div className="brand">
          <div className="brandMark">TA</div>
          <div>
            <strong>TenderAI</strong>
            <span>Enterprise Bid Desk</span>
          </div>
        </div>
        <nav className="nav">
          <NavButton active={tab === "command"} icon={<Gauge size={18} />} label="Command" onClick={() => setTab("command")} />
          <NavButton active={tab === "vault"} icon={<ShieldCheck size={18} />} label="Vault" onClick={() => setTab("vault")} />
          <NavButton active={tab === "reports"} icon={<FileCheck2 size={18} />} label="Reports" onClick={() => setTab("reports")} />
          <NavButton active={tab === "admin"} icon={<Activity size={18} />} label="Admin" onClick={() => setTab("admin")} />
        </nav>
        <div className="sidebarFooter">
          <span>Parser success</span>
          <strong>{metrics.parser_success_rate}%</strong>
        </div>
      </aside>

      <section className="workspace">
        <header className="topbar">
          <div>
            <p className="eyebrow">Public tender intelligence</p>
            <h1>{tabTitle(tab)}</h1>
          </div>
          <div className="topbarActions">
            <span className="statusBadge">
              <span />
              Live workspace
            </span>
            <button className="iconButton" title="Refresh data" onClick={loadAll} disabled={loading}>
              <RefreshCw size={18} />
            </button>
            <button className="primaryButton" onClick={runMatchCheck} disabled={busy || !selectedTender || !selectedCompany}>
              <FileSearch size={18} />
              Check Match
            </button>
          </div>
        </header>

        {error ? (
          <div className="alert" role="alert">
            <AlertTriangle size={18} />
            <span>{error}</span>
          </div>
        ) : null}

        <section className="metricsGrid" aria-label="Platform metrics">
          <Metric label="Tenders indexed" value={metrics.tenders} icon={<Database size={18} />} tone="teal" />
          <Metric label="Open tenders" value={metrics.open_tenders} icon={<FileSearch size={18} />} tone="indigo" />
          <Metric label="Reports generated" value={metrics.reports} icon={<FileCheck2 size={18} />} tone="amber" />
          <Metric label="Avg match score" value={metrics.avg_match_score || "-"} icon={<Gauge size={18} />} tone="green" />
        </section>

        {tab === "command" ? (
          <CommandCenter
            tenders={tenders}
            total={totalTenders}
            selectedTender={selectedTender}
            query={query}
            location={location}
            category={category}
            categories={categories}
            loading={loading}
            setQuery={setQuery}
            setLocation={setLocation}
            setCategory={setCategory}
            onSearch={loadAll}
            onSelectTender={setSelectedTenderId}
            onOpenDetail={() => setTab("detail")}
          />
        ) : null}

        {tab === "detail" ? (
          <TenderDetailPage
            tender={selectedTender}
            company={selectedCompany}
            companyDocuments={documents}
            refreshing={refreshingDetail}
            onBack={() => setTab("command")}
            onRunMatch={runMatchCheck}
            onRefreshDetail={refreshSelectedTenderDetail}
          />
        ) : null}

        {tab === "vault" ? (
          <Vault
            companies={companies}
            documents={documents}
            selectedCompany={selectedCompany}
            onSelectCompany={setSelectedCompanyId}
            onDocumentsChange={setDocuments}
          />
        ) : null}
        {tab === "reports" ? <Reports reports={reports} tender={selectedTender} company={selectedCompany} latestReport={latestReport} /> : null}
        {tab === "admin" ? <Admin runs={runs} metrics={metrics} onIngest={ingestSample} busy={busy} /> : null}
      </section>
    </main>
  );
}

function tabTitle(tab: Tab) {
  return {
    command: "Tender Command Center",
    detail: "Tender Detail Workspace",
    vault: "Company Document Vault",
    reports: "Bid Readiness Reports",
    admin: "Ingestion and Governance"
  }[tab];
}

function NavButton({ active, icon, label, onClick }: { active: boolean; icon: ReactNode; label: string; onClick: () => void }) {
  return (
    <button className={`navButton ${active ? "active" : ""}`} onClick={onClick}>
      {icon}
      <span>{label}</span>
    </button>
  );
}

function Metric({ label, value, icon, tone }: { label: string; value: string | number; icon: ReactNode; tone: string }) {
  return (
    <div className={`metricCard ${tone}`}>
      <div className="metricIcon">{icon}</div>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function CommandCenter(props: {
  tenders: Tender[];
  total: number;
  selectedTender?: Tender;
  query: string;
  location: string;
  category: string;
  categories: string[];
  loading: boolean;
  setQuery: (value: string) => void;
  setLocation: (value: string) => void;
  setCategory: (value: string) => void;
  onSearch: () => void;
  onSelectTender: (id: number) => void;
  onOpenDetail: () => void;
}) {
  return (
    <div className="commandGrid">
      <section className="panel opportunityPanel">
        <div className="panelHeader">
          <div>
            <h2>Opportunity Queue</h2>
            <span>{props.total} tenders available from configured sources</span>
          </div>
          <div className="panelHeaderActions">
            <div className="sourceSummary">
              <span>CPPP</span>
              <strong>{props.tenders.length}</strong>
            </div>
            <button className="secondaryButton" onClick={props.onSearch}>
              <Search size={16} />
              Search
            </button>
          </div>
        </div>
        <div className="filters">
          <label>
            <Search size={16} />
            <input value={props.query} onChange={(event) => props.setQuery(event.target.value)} placeholder="Search tenders" />
          </label>
          <label>
            <Building2 size={16} />
            <input value={props.location} onChange={(event) => props.setLocation(event.target.value)} placeholder="Location" />
          </label>
          <label>
            <SlidersHorizontal size={16} />
            <select value={props.category} onChange={(event) => props.setCategory(event.target.value)}>
              <option value="">All categories</option>
              {props.categories.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="opportunityList">
          {props.loading ? (
            <div className="loadingState">Loading tender intelligence...</div>
          ) : (
            props.tenders.map((tender) => (
              <article key={tender.id} className={`opportunityItem ${props.selectedTender?.id === tender.id ? "selected" : ""}`}>
                <button className="opportunitySelect" onClick={() => props.onSelectTender(tender.id)}>
                  <div className="opportunityMain">
                    <div className="opportunityTopLine">
                      <div className="opportunityKicker">
                        <span>{tender.source_portal}</span>
                        <span>{tender.reference_number}</span>
                      </div>
                      <span className="opportunityParse">{Math.round(tender.extraction_confidence * 100)}% parsed</span>
                    </div>
                    <strong>{tender.title}</strong>
                    <div className="opportunityFacts">
                      <span><MapPin size={13} />{tender.location || "India"}</span>
                      <span><CalendarClock size={13} />{tender.submission_deadline || "Deadline NA"}</span>
                      <span><BadgeIndianRupee size={13} />{inr(tender.tender_value_inr)}</span>
                    </div>
                    <p>{tender.work_description || tender.product_category || "Tender details pending extraction."}</p>
                  </div>
                </button>
                <button
                  className="rowDetailButton"
                  onClick={() => {
                    props.onSelectTender(tender.id);
                    props.onOpenDetail();
                  }}
                >
                  <FileSearch size={16} />
                  Open details
                </button>
              </article>
            ))
          )}
        </div>
      </section>
    </div>
  );
}

function TenderDetailPage({
  tender,
  company,
  companyDocuments,
  refreshing,
  onBack,
  onRunMatch,
  onRefreshDetail
}: {
  tender?: Tender;
  company?: Company;
  companyDocuments: CompanyDocument[];
  refreshing: boolean;
  onBack: () => void;
  onRunMatch: () => void;
  onRefreshDetail: () => Promise<Tender | undefined>;
}) {
  if (!tender) {
    return (
      <section className="panel">
        <p className="emptyState">Select a tender from the command center first.</p>
      </section>
    );
  }

  const currentTender = tender;
  const requiredDocuments = splitPipe(currentTender.required_documents);
  const tenderId = currentTender.id;
  const sourceDocuments = getSourceDocuments(currentTender);
  const [cachedDocumentIndexes, setCachedDocumentIndexes] = useState<number[]>([]);
  const [cacheMessage, setCacheMessage] = useState("");
  const [cachingDocuments, setCachingDocuments] = useState(false);
  const cachedDocumentSet = useMemo(() => new Set(cachedDocumentIndexes), [cachedDocumentIndexes]);
  const detailFields = [
    ["Reference", currentTender.reference_number],
    ["Tender ID", currentTender.tender_id],
    ["Buyer", currentTender.buyer_organisation],
    ["Department", currentTender.buyer_department],
    ["Tender type", currentTender.tender_type],
    ["Category", currentTender.product_category || currentTender.tender_category],
    ["Location", [currentTender.location, currentTender.pincode].filter(Boolean).join(" - ")],
    ["Tender value", inr(currentTender.tender_value_inr)],
    ["EMD", inr(currentTender.emd_amount_inr)],
    ["Tender fee", inr(currentTender.tender_fee_inr)],
    ["Published", currentTender.published_date],
    ["Submission deadline", currentTender.submission_deadline],
    ["Bid opening", currentTender.bid_opening_date],
    ["Work period", currentTender.period_of_work_days ? `${currentTender.period_of_work_days} days` : ""],
  ];

  useEffect(() => {
    let cancelled = false;
    listCachedTenderDocumentIndexes(tenderId, sourceDocuments.map((item) => item.index))
      .then((indexes) => {
        if (!cancelled) setCachedDocumentIndexes(indexes);
      })
      .catch(() => {
        if (!cancelled) setCachedDocumentIndexes([]);
      });
    return () => {
      cancelled = true;
    };
  }, [tenderId, currentTender.document_names, currentTender.document_links]);

  async function cacheOneSourceDocument(nextTender: Tender, document: SourceDocument) {
    const response = await api.downloadTenderDocument(nextTender.id, document.index);
    const blob = await response.blob();
    const record = {
      id: tenderDocumentCacheKey(nextTender.id, document.index),
      tenderId: nextTender.id,
      documentIndex: document.index,
      name: document.name,
      sourceUrl: document.url,
      mimeType: blob.type || response.headers.get("content-type") || "application/octet-stream",
      cachedAt: new Date().toISOString(),
      blob
    };
    await putTenderDocument(record);
    return record;
  }

  async function cacheSourceDocuments(nextTender: Tender) {
    const documentsToCache = getSourceDocuments(nextTender).filter((item) => item.downloadable);
    if (!documentsToCache.length) {
      setCacheMessage("No downloadable source documents found for browser cache.");
      return;
    }

    setCachingDocuments(true);
    setCacheMessage(`Caching ${documentsToCache.length} source documents in this browser...`);
    const results = await Promise.allSettled(
      documentsToCache.map(async (document) => {
        await cacheOneSourceDocument(nextTender, document);
        return document.index;
      })
    );
    const cachedIndexes = results.flatMap((result) => (result.status === "fulfilled" ? [result.value] : []));
    setCachedDocumentIndexes(cachedIndexes);
    setCacheMessage(
      cachedIndexes.length === documentsToCache.length
        ? `${cachedIndexes.length} documents cached in this browser.`
        : `${cachedIndexes.length}/${documentsToCache.length} documents cached. Open the portal for documents that still require a live official session.`
    );
    setCachingDocuments(false);
  }

  async function refreshAndCacheDocuments() {
    setCacheMessage("Refreshing official session before browser caching...");
    const updated = await onRefreshDetail();
    if (updated) {
      await cacheSourceDocuments(updated);
    } else {
      setCacheMessage("Official portal rejected live refresh. Use the portal search handoff, or try again after restarting the eProcure session.");
    }
  }

  async function openSourceDocument(document: SourceDocument) {
    const cached = await getTenderDocument(tenderId, document.index);
    if (cached) {
      openCachedTenderDocument(cached);
      return;
    }
    if (document.downloadable) {
      setCacheMessage(`Downloading ${document.name} into this browser...`);
      try {
        const record = await cacheOneSourceDocument(currentTender, document);
        setCachedDocumentIndexes((current) => Array.from(new Set([...current, document.index])));
        setCacheMessage(`${document.name} cached in this browser.`);
        openCachedTenderDocument(record);
        return;
      } catch (err) {
        setCacheMessage(
          err instanceof Error
            ? `${err.message}. Open the official portal and search by reference.`
            : "Document cache failed. Open the official portal and search by reference."
        );
      }
    }
    window.open(currentTender.source_url || document.url, "_blank", "noopener,noreferrer");
  }

  return (
    <div className="detailWorkspace">
      <section className="panel detailHeroPanel">
        <div className="detailHeroTop">
          <button className="secondaryButton" onClick={onBack}>
            Back to Queue
          </button>
          <div className="detailHeroActions">
            <a className="iconLink" href={tender.detail_url} target="_blank" rel="noreferrer" title="Open source tender">
              <ExternalLink size={17} />
            </a>
            <button className="secondaryButton" onClick={refreshAndCacheDocuments} disabled={refreshing || cachingDocuments}>
              <RefreshCw size={17} />
              {refreshing || cachingDocuments ? "Extracting..." : "Run Detail Extraction"}
            </button>
            <button className="primaryButton" onClick={onRunMatch} disabled={!company}>
              <FileSearch size={17} />
              Check Match
            </button>
          </div>
        </div>
        <div className="detailHeroContent">
          <span>{tender.source_portal}</span>
          <h2>{tender.title}</h2>
          <p>{tender.work_description || "Run detail extraction to refresh tender description and document evidence."}</p>
        </div>
      </section>

      <section className="extractionBanner">
        <div>
          <strong>Targeted extraction</strong>
          <span>Runs only for this tender, refreshes session detail URLs where possible, and updates richer fields/documents without slowing the tender queue.</span>
        </div>
        <span className="pill">{Math.round(tender.extraction_confidence * 100)}% confidence</span>
      </section>

      <OfficialSubmissionConnector
        tender={tender}
        company={company}
        requiredDocuments={requiredDocuments}
        companyDocuments={companyDocuments}
        refreshing={refreshing || cachingDocuments}
        cacheMessage={cacheMessage}
        onRefreshDetail={refreshAndCacheDocuments}
      />

      <div className="detailPageGrid">
        <section className="panel">
          <div className="panelHeader">
            <div>
              <h2>Extracted Tender Fields</h2>
              <span>Normalized fields used by matching and reports</span>
            </div>
          </div>
          <div className="fieldGrid">
            {detailFields.map(([label, value]) => (
              <div className="fieldCard" key={label}>
                <span>{label}</span>
                <strong>{value || "NA"}</strong>
              </div>
            ))}
          </div>
        </section>

        <section className="panel">
          <div className="panelHeader">
            <div>
              <h2>Documents and Evidence</h2>
              <span>Parsed requirements and downloadable source files</span>
            </div>
          </div>
          <div className="detailDocuments">
            <div>
              <strong>Required evidence</strong>
              {requiredDocuments.length ? (
                requiredDocuments.slice(0, 16).map((item) => <span key={item}>{item}</span>)
              ) : (
                <span>Run detail extraction or refer to source tender documents.</span>
              )}
            </div>
            <div>
              <div className="sourceDocumentHeader">
                <strong>Source documents</strong>
                {sourceDocuments.some((item) => item.sessionBound) ? (
                  <button className="miniButton" onClick={refreshAndCacheDocuments} disabled={refreshing || cachingDocuments}>
                    <RefreshCw size={14} />
                    {refreshing || cachingDocuments ? "Refreshing" : "Refresh + cache"}
                  </button>
                ) : null}
              </div>
              {cacheMessage ? (
                <span className="sourceHint">{cacheMessage}</span>
              ) : sourceDocuments.some((item) => item.sessionBound) ? (
                <span className="sourceHint">CPPP links expire. Run detail extraction to download these files into this browser, then document clicks open the cached local copy.</span>
              ) : null}
              {sourceDocuments.length ? (
                sourceDocuments.slice(0, 16).map((item) => (
                  <button className={`sourceDocLink ${item.sessionBound ? "sessionBound" : ""}`} onClick={() => openSourceDocument(item)} key={`${item.name}-${item.url}`}>
                    <FileCheck2 size={15} />
                    <span>
                      <strong>{item.name}</strong>
                      {cachedDocumentSet.has(item.index) ? (
                        <small>Cached in this browser</small>
                      ) : item.sessionBound ? (
                        <small>Session-scoped official link</small>
                      ) : null}
                    </span>
                    {cachedDocumentSet.has(item.index) ? <Database size={14} /> : <ExternalLink size={14} />}
                  </button>
                ))
              ) : (
                <span>No document filenames extracted yet.</span>
              )}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}

function OfficialSubmissionConnector({
  tender,
  company,
  requiredDocuments,
  companyDocuments,
  refreshing,
  cacheMessage,
  onRefreshDetail
}: {
  tender: Tender;
  company?: Company;
  requiredDocuments: string[];
  companyDocuments: CompanyDocument[];
  refreshing: boolean;
  cacheMessage: string;
  onRefreshDetail: () => void;
}) {
  const [copyMessage, setCopyMessage] = useState("");
  const officialUrl = tender.detail_url || tender.source_url;
  const portalUrl = tender.source_url || tender.detail_url;
  const hasSessionBoundLinks = getSourceDocuments(tender).some((item) => item.sessionBound) || isSessionBoundUrl(officialUrl);
  const requirements = requiredDocuments.length ? requiredDocuments : ["Refer official tender document for submission requirements"];
  const handoffMatches = requirements.slice(0, 6).map((requirement) => ({
    requirement,
    document: findVaultDocument(requirement, companyDocuments)
  }));
  const readyCount = handoffMatches.filter((item) => item.document?.status === "verified").length;

  function exportManifest() {
    const manifest = {
      generated_at: new Date().toISOString(),
      connector_mode: "assisted_official_portal_handoff",
      tender: {
        id: tender.id,
        source_portal: tender.source_portal,
        tender_id: tender.tender_id,
        reference_number: tender.reference_number,
        title: tender.title,
        official_tender_url: tender.detail_url,
        official_portal_url: tender.source_url,
        submission_deadline: tender.submission_deadline
      },
      company: company
        ? {
            id: company.id,
            name: company.name,
            legal_name: company.legal_name,
            gstin: company.gstin,
            pan: company.pan
          }
        : null,
      required_evidence: requirements,
      mapped_vault_documents: handoffMatches.map((item) => ({
        requirement: item.requirement,
        document_type: item.document?.document_type ?? "",
        file_name: item.document?.file_name ?? "",
        status: item.document?.status ?? "missing",
        confidence: item.document?.confidence ?? 0
      })),
      source_documents: getSourceDocuments(tender),
      controls: [
        "Open the official portal for final submission.",
        "Use buyer portal credentials, DSC/OTP, and CAPTCHA where required.",
        "Do not auto-submit without explicit authorized user approval."
      ]
    };
    const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `tender-${tender.id}-bid-handoff.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  async function copyPortalValue(label: string, value: string) {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      setCopyMessage(`${label} copied`);
    } catch {
      setCopyMessage(`${label}: ${value}`);
    }
    window.setTimeout(() => setCopyMessage(""), 2200);
  }

  return (
    <section className="panel submissionPanel">
      <div className="submissionTop">
        <div className="submissionIntro">
          <span className="connectorEyebrow">
            <Link2 size={15} />
            Official submission connector
          </span>
          <h2>Bid handoff without duplicate document work</h2>
          <p>
            Prepare the client vault documents for this tender, then continue on the official portal where login,
            DSC/OTP, CAPTCHA, fee payment, and final submit controls belong.
          </p>
          {hasSessionBoundLinks ? (
            <div className="sessionNotice">
              <AlertTriangle size={16} />
              <span>Official eProcure links are live-session URLs. If the portal says stale session, refresh the official session or search the portal with the tender reference.</span>
            </div>
          ) : null}
          {cacheMessage ? <div className="cacheNotice">{cacheMessage}</div> : null}
        </div>
        <div className="officialActions">
          <button className="secondaryButton" onClick={onRefreshDetail} disabled={refreshing}>
            <RefreshCw size={17} />
            {refreshing ? "Refreshing..." : "Refresh session"}
          </button>
          <a className="secondaryButton" href={officialUrl} target="_blank" rel="noreferrer">
            <ExternalLink size={17} />
            Official tender
          </a>
          <a className="secondaryButton" href={portalUrl} target="_blank" rel="noreferrer">
            <Send size={17} />
            Submit on portal
          </a>
          <button className="primaryButton" onClick={exportManifest} disabled={!company}>
            <PackageCheck size={17} />
            Export bid pack
          </button>
        </div>
      </div>

      <div className="portalSearchPack">
        <span>Portal search handoff</span>
        <button className="copyChip" onClick={() => copyPortalValue("Reference", tender.reference_number)}>
          <Copy size={14} />
          {tender.reference_number || "No reference"}
        </button>
        <button className="copyChip" onClick={() => copyPortalValue("Tender ID", tender.tender_id)}>
          <Copy size={14} />
          {tender.tender_id || "No tender ID"}
        </button>
        {copyMessage ? <strong>{copyMessage}</strong> : null}
      </div>

      <div className="connectorGrid">
        <article className="connectorCard">
          <div className="connectorCardHeader">
            <UploadCloud size={18} />
            <strong>Connector mode</strong>
          </div>
          <div className="connectorStatus">
            <span className="statusDot ready" />
            <div>
              <strong>Assisted handoff active</strong>
              <span>Direct upload can be enabled only through a credentialed portal adapter approved by the buyer site.</span>
            </div>
          </div>
          <div className="connectorSteps">
            <span><ClipboardCheck size={15} /> Bid pack manifest</span>
            <span><RefreshCw size={15} /> Fresh session refresh</span>
            <span><LockKeyhole size={15} /> User-controlled portal login</span>
            <span><ShieldCheck size={15} /> Final submission approval</span>
          </div>
        </article>

        <article className="connectorCard handoffCard">
          <div className="connectorCardHeader">
            <FileCheck2 size={18} />
            <strong>{readyCount}/{handoffMatches.length} vault matches ready</strong>
          </div>
          <div className="handoffList">
            {handoffMatches.map((item) => (
              <div className="handoffItem" key={item.requirement}>
                <div>
                  <span>{item.requirement}</span>
                  <strong>{item.document?.file_name ?? "Needs upload or review"}</strong>
                </div>
                <span className={`pill ${item.document?.status === "verified" ? "success" : ""}`}>
                  {item.document ? statusLabel(item.document.status) : "Missing"}
                </span>
              </div>
            ))}
          </div>
        </article>
      </div>
    </section>
  );
}

type SourceDocument = {
  index: number;
  name: string;
  url: string;
  sessionBound: boolean;
  downloadable: boolean;
};

function getSourceDocuments(tender: Tender): SourceDocument[] {
  const names = splitPipe(tender.document_names);
  const links = splitPipe(tender.document_links);
  const fallbackUrl = tender.detail_url || tender.source_url;

  if (!names.length && links.length) {
    return links.map((url, index) => ({
      index,
      name: `Source document ${index + 1}`,
      url,
      sessionBound: isSessionBoundUrl(url),
      downloadable: true
    }));
  }

  return names
    .map((name, index) => ({
      index,
      name,
      url: links[index] || fallbackUrl,
      sessionBound: isSessionBoundUrl(links[index] || fallbackUrl),
      downloadable: Boolean(links[index])
    }))
    .filter((item) => item.url);
}

function isSessionBoundUrl(url: string) {
  const value = url.toLowerCase();
  return value.includes("eprocure.gov.in") && (value.includes("session=") || value.includes("directlink"));
}

function findVaultDocument(requirement: string, documents: CompanyDocument[]) {
  const requirementText = normalizeForMatch(requirement);
  const directMatch = requirementDocumentAliases.find((alias) => alias.requirement.some((token) => requirementText.includes(token)));
  if (directMatch) {
    const document = documents.find((item) => {
      const documentText = normalizeForMatch(`${item.document_type} ${item.file_name}`);
      return directMatch.documents.some((token) => documentText.includes(token));
    });
    return document;
  }

  const requirementWords = requirementText
    .split(" ")
    .filter((word) => word.length >= 4 && !genericRequirementWords.has(word));
  return documents.find((item) => {
    const documentText = normalizeForMatch(`${item.document_type} ${item.file_name}`);
    return requirementWords.some((word) => documentText.includes(word));
  });
}

function normalizeForMatch(value: string) {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

const requirementDocumentAliases = [
  { requirement: ["gst", "goods service"], documents: ["gst"] },
  { requirement: ["pan", "permanent account"], documents: ["pan"] },
  { requirement: ["epfo", "pf ", "provident"], documents: ["epfo", "pf"] },
  { requirement: ["esic", "esi "], documents: ["esic", "esi"] },
  { requirement: ["turnover", "networth", "solvency"], documents: ["turnover", "networth", "solvency"] },
  { requirement: ["experience", "similar work", "performance"], documents: ["experience", "performance"] },
  { requirement: ["affidavit", "undertaking"], documents: ["affidavit", "undertaking"] },
  { requirement: ["acceptance"], documents: ["acceptance"] },
  { requirement: ["emd", "challan", "demand draft"], documents: ["emd", "challan", "demand draft"] },
  { requirement: ["boq", "price bid"], documents: ["boq", "price bid"] }
];

const genericRequirementWords = new Set([
  "copy",
  "document",
  "documents",
  "tender",
  "certificate",
  "certificates",
  "current",
  "report",
  "reports",
  "paper",
  "stamp",
  "signed",
  "regular",
  "specified",
  "provisions",
  "value"
]);

function Vault({
  companies,
  documents,
  selectedCompany,
  onSelectCompany,
  onDocumentsChange
}: {
  companies: Company[];
  documents: CompanyDocument[];
  selectedCompany?: Company;
  onSelectCompany: (id: number) => void;
  onDocumentsChange: (documents: CompanyDocument[]) => void;
}) {
  const [activeDocumentId, setActiveDocumentId] = useState<number | null>(documents[0]?.id ?? null);
  const [draft, setDraft] = useState<CompanyDocumentUpdate>({
    document_type: "",
    file_name: "",
    status: "verified",
    confidence: 0.9
  });
  const [savingDocument, setSavingDocument] = useState(false);
  const [documentMessage, setDocumentMessage] = useState("");

  const activeDocument = documents.find((document) => document.id === activeDocumentId) ?? documents[0];

  useEffect(() => {
    if (!documents.length) {
      setActiveDocumentId(null);
      return;
    }
    if (!activeDocumentId || !documents.some((document) => document.id === activeDocumentId)) {
      setActiveDocumentId(documents[0].id);
    }
  }, [documents, activeDocumentId]);

  useEffect(() => {
    if (!activeDocument) return;
    setDraft({
      document_type: activeDocument.document_type,
      file_name: activeDocument.file_name,
      status: activeDocument.status,
      confidence: activeDocument.confidence
    });
    setDocumentMessage("");
  }, [activeDocument?.id]);

  async function saveDocumentUpdate() {
    if (!selectedCompany || !activeDocument) return;
    setSavingDocument(true);
    setDocumentMessage("");
    try {
      const updated = await api.updateDocument(selectedCompany.id, activeDocument.id, draft);
      onDocumentsChange(documents.map((document) => (document.id === updated.id ? updated : document)));
      setDocumentMessage("Document details updated.");
    } catch (err) {
      setDocumentMessage(err instanceof Error ? err.message : "Document update failed.");
    } finally {
      setSavingDocument(false);
    }
  }

  return (
    <div className="twoColumn">
      <section className="panel">
        <div className="panelHeader">
          <div>
            <h2>Company Profile</h2>
            <span>Tenant-isolated pilot workspace</span>
          </div>
        </div>
        <div className="companyList">
          {companies.map((company) => (
            <button key={company.id} className={`companyItem ${selectedCompany?.id === company.id ? "active" : ""}`} onClick={() => onSelectCompany(company.id)}>
              <Building2 size={18} />
              <span>
                <strong>{company.name}</strong>
                <small>{company.industry || "General bidder"}</small>
              </span>
            </button>
          ))}
        </div>
        {selectedCompany ? (
          <dl className="detailList compact">
            <div>
              <dt>Turnover</dt>
              <dd>{inr(selectedCompany.annual_turnover_inr)}</dd>
            </div>
            <div>
              <dt>Experience</dt>
              <dd>{selectedCompany.years_experience} years</dd>
            </div>
            <div>
              <dt>Location</dt>
              <dd>{selectedCompany.location || "NA"}</dd>
            </div>
            <div>
              <dt>Certifications</dt>
              <dd>{selectedCompany.certifications || "NA"}</dd>
            </div>
          </dl>
        ) : null}
      </section>
      <section className="panel wide">
        <div className="panelHeader">
          <div>
            <h2>Verified Documents</h2>
            <span>Used by bid-readiness checks and report provenance</span>
          </div>
          <span className="pill success">{documents.length} active</span>
        </div>
        <div className="documentEditor">
          <div className="documentEditorHeader">
            <div>
              <h3>Update Uploaded Document</h3>
              <span>{activeDocument ? `Editing ${activeDocument.document_type}` : "Select a document to update"}</span>
            </div>
            <span className="pill">{activeDocument?.status ?? "No document"}</span>
          </div>
          {activeDocument ? (
            <>
              <div className="editorFields">
                <label>
                  Document type
                  <input
                    value={draft.document_type}
                    onChange={(event) => setDraft((current) => ({ ...current, document_type: event.target.value }))}
                  />
                </label>
                <label>
                  Replacement file name
                  <input
                    value={draft.file_name}
                    onChange={(event) => setDraft((current) => ({ ...current, file_name: event.target.value }))}
                  />
                </label>
                <label>
                  Review status
                  <select value={draft.status} onChange={(event) => setDraft((current) => ({ ...current, status: event.target.value }))}>
                    <option value="verified">Verified</option>
                    <option value="needs_review">Needs review</option>
                    <option value="expired">Expired</option>
                    <option value="replaced">Replaced</option>
                  </select>
                </label>
                <label>
                  Confidence
                  <input
                    type="number"
                    min="0"
                    max="100"
                    value={Math.round(draft.confidence * 100)}
                    onChange={(event) =>
                      setDraft((current) => ({
                        ...current,
                        confidence: Math.max(0, Math.min(100, Number(event.target.value) || 0)) / 100
                      }))
                    }
                  />
                </label>
              </div>
              <div className="editorActions">
                <button className="primaryButton" onClick={saveDocumentUpdate} disabled={savingDocument}>
                  <Save size={17} />
                  Save Update
                </button>
                {documentMessage ? <span>{documentMessage}</span> : null}
              </div>
            </>
          ) : (
            <p className="emptyState">No documents are available for this company profile.</p>
          )}
        </div>
        <div className="documentGrid">
          {documents.map((document) => (
            <article className={`documentCard ${activeDocument?.id === document.id ? "active" : ""}`} key={document.id}>
              <div className="documentIconRow">
                <FileCheck2 size={20} />
                <button className="miniButton" onClick={() => setActiveDocumentId(document.id)}>
                  <Pencil size={15} />
                  Edit
                </button>
              </div>
              <strong>{document.document_type}</strong>
              <span>{document.file_name}</span>
              <small>{Math.round(document.confidence * 100)}% confidence · {statusLabel(document.status)}</small>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}

function Reports({ reports, tender, company, latestReport }: { reports: MatchReport[]; tender?: Tender; company?: Company; latestReport?: MatchReport }) {
  return (
    <div className="twoColumn">
      <section className="panel">
        <div className="panelHeader">
          <div>
            <h2>Latest Report</h2>
            <span>{company?.name ?? "No company selected"}</span>
          </div>
          {latestReport ? <Score score={latestReport.score} /> : null}
        </div>
        {latestReport ? (
          <>
            <div className="readinessStatus">
              <CheckCircle2 size={20} />
              <strong>{statusLabel(latestReport.eligibility_status)}</strong>
              <span>Deadline risk: {latestReport.deadline_risk}</span>
            </div>
            <ReportBlock label="Missing documents" value={latestReport.missing_documents || "No critical missing documents detected."} />
            <ReportBlock label="Weak evidence" value={latestReport.weak_documents || "No weak evidence flagged by current rules."} />
            <ReportBlock label="Recommendations" value={latestReport.recommendations} />
            <ReportBlock label="Source provenance" value={latestReport.source_provenance} />
          </>
        ) : (
          <p className="emptyState">Run a match check from the command center to generate a report.</p>
        )}
      </section>
      <section className="panel wide">
        <div className="panelHeader">
          <div>
            <h2>Report History</h2>
            <span>{tender?.reference_number ?? "All generated reports"}</span>
          </div>
        </div>
        <div className="historyList">
          {reports.map((report) => (
            <article key={report.id} className="historyItem">
              <Score score={report.score} />
              <div>
                <strong>{statusLabel(report.eligibility_status)}</strong>
                <span>Report #{report.id} · {new Date(report.created_at).toLocaleString()}</span>
              </div>
              <small>{report.model_version}</small>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}

function ReportBlock({ label, value }: { label: string; value: string }) {
  return (
    <div className="reportBlock">
      <strong>{label}</strong>
      <p>{splitPipe(value).join(", ") || value}</p>
    </div>
  );
}

function Score({ score }: { score: number }) {
  return <div className={`score ${score >= 80 ? "good" : score >= 65 ? "watch" : "risk"}`}>{score}</div>;
}

function Admin({ runs, metrics, onIngest, busy }: { runs: ScraperRun[]; metrics: Metrics; onIngest: () => void; busy: boolean }) {
  return (
    <div className="twoColumn">
      <section className="panel">
        <div className="panelHeader">
          <div>
            <h2>Controls</h2>
            <span>Source ingestion and governance</span>
          </div>
        </div>
        <button className="primaryButton full" onClick={onIngest} disabled={busy}>
          <RefreshCw size={18} />
          Run Sample Ingestion
        </button>
        <div className="governanceList">
          <span><ShieldCheck size={16} /> Source links preserved</span>
          <span><ShieldCheck size={16} /> Raw CSV seed retained</span>
          <span><ShieldCheck size={16} /> AI output marked advisory</span>
          <span><ShieldCheck size={16} /> Audit logs enabled</span>
        </div>
      </section>
      <section className="panel wide">
        <div className="panelHeader">
          <div>
            <h2>Scraper Health</h2>
            <span>Document extraction success: {metrics.document_extraction_success_rate}%</span>
          </div>
        </div>
        <div className="historyList">
          {runs.map((run) => (
            <article key={run.id} className="historyItem">
              <div className={`runDot ${run.status}`} />
              <div>
                <strong>{run.status}</strong>
                <span>{run.records_inserted} inserted from {run.records_found} records</span>
              </div>
              <small>{new Date(run.started_at).toLocaleString()}</small>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
