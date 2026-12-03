import {
  Activity,
  AlertTriangle,
  ArrowUp,
  BadgeIndianRupee,
  BrainCircuit,
  Building2,
  CalendarClock,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  Copy,
  CircleSlash,
  Database,
  ExternalLink,
  FileCheck2,
  FileSearch,
  Gauge,
  Globe2,
  Inbox,
  Link2,
  ListChecks,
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
  Sparkles,
  Trash2,
  UploadCloud,
  X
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
import { openExternalUrl, safeExternalUrl } from "./lib/url";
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
  ProductionReadiness,
  RfpResponseDraft,
  ScraperRun,
  SourceRun,
  Tender,
  TenderImportRequest,
  TenderShortlist,
  TenderSource
} from "./types";
import "./styles/app.css";

type Tab = "command" | "copilot" | "detail" | "vault" | "reports" | "admin";

const emptyMetrics: Metrics = {
  tenders: 0,
  companies: 0,
  reports: 0,
  open_tenders: 0,
  source_count: 0,
  reachable_sources: 0,
  manual_sources: 0,
  blocked_sources: 0,
  avg_match_score: 0,
  parser_success_rate: 0,
  document_extraction_success_rate: 0,
  average_data_quality_score: 0,
  enriched_tenders: 0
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
  const [sources, setSources] = useState<TenderSource[]>([]);
  const [sourceResults, setSourceResults] = useState<SourceRun[]>([]);
  const [productionReadiness, setProductionReadiness] = useState<ProductionReadiness | null>(null);
  const [partnerUsage, setPartnerUsage] = useState<PartnerUsageSummary | null>(null);
  const [importPayload, setImportPayload] = useState("");
  const [selectedTenderId, setSelectedTenderId] = useState<number | null>(null);
  const [selectedCompanyId, setSelectedCompanyId] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [location, setLocation] = useState("");
  const [category, setCategory] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refreshingDetail, setRefreshingDetail] = useState(false);
  const [error, setError] = useState("");
  const [workflowMessage, setWorkflowMessage] = useState("");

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
      const [metricData, tenderData, companyData, reportData, runData, sourceData, readinessData, partnerUsageData] = await Promise.all([
        api.metrics(),
        api.tenders(params),
        api.companies(),
        api.reports(),
        api.scraperRuns(),
        api.sources(),
        api.productionReadiness(),
        api.partnerUsage()
      ]);
      setMetrics(metricData);
      setTenders(tenderData.items);
      setTotalTenders(tenderData.total);
      setCompanies(companyData);
      setReports(reportData);
      setRuns(runData);
      setSources(sourceData);
      setProductionReadiness(readinessData);
      setPartnerUsage(partnerUsageData);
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

  async function syncSources() {
    setBusy(true);
    setError("");
    try {
      const synced = await api.syncSources();
      setSources(synced);
      setTab("admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Source sync failed");
    } finally {
      setBusy(false);
    }
  }

  async function dryRunSources() {
    setBusy(true);
    setError("");
    try {
      const results = await api.probeSources();
      setSourceResults(results);
      const [sourceData, metricData] = await Promise.all([api.sources(), api.metrics()]);
      setSources(sourceData);
      setMetrics(metricData);
      setTab("admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Source probe failed");
    } finally {
      setBusy(false);
    }
  }

  async function ingestConfiguredSources() {
    setBusy(true);
    setError("");
    try {
      const results = await api.ingestSources();
      setSourceResults(results);
      await loadAll();
      setTab("admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Configured source ingestion failed");
    } finally {
      setBusy(false);
    }
  }

  async function createCompany(payload: CompanyCreate) {
    setBusy(true);
    setError("");
    try {
      const created = await api.createCompany(payload);
      setCompanies((current) => [...current, created]);
      setSelectedCompanyId(created.id);
      setDocuments([]);
      const metricData = await api.metrics();
      setMetrics(metricData);
      return created;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Company onboarding failed");
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function deleteCompany(companyId: number, confirmName: string) {
    setBusy(true);
    setError("");
    try {
      const result = await api.deleteCompany(companyId, confirmName);
      const remainingCompanies = companies.filter((company) => company.id !== companyId);
      setCompanies(remainingCompanies);
      setReports((current) => current.filter((report) => report.company_id !== companyId));
      if (selectedCompanyId === companyId) {
        setSelectedCompanyId(remainingCompanies[0]?.id ?? null);
        setDocuments([]);
      }
      const metricData = await api.metrics();
      setMetrics(metricData);
      return result;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Company deletion failed");
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function addCompanyDocument(payload: CompanyDocumentCreate) {
    if (!selectedCompany) return undefined;
    setBusy(true);
    setError("");
    try {
      const created = await api.addDocument(selectedCompany.id, payload);
      setDocuments((current) => [...current, created]);
      return created;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document creation failed");
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function uploadCompanyDocument(payload: { document_type: string; status: string; confidence: number; file: File }) {
    if (!selectedCompany) return undefined;
    setBusy(true);
    setError("");
    try {
      const created = await api.uploadDocument(selectedCompany.id, payload);
      setDocuments((current) => [...current, created]);
      return created;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document upload failed");
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function importTenderFeed() {
    setBusy(true);
    setError("");
    try {
      const payload = JSON.parse(importPayload) as TenderImportRequest;
      const result = await api.importTenders(payload);
      setSourceResults([result]);
      setImportPayload("");
      await loadAll();
      setTab("admin");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tender import failed");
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

  async function enrichCpppQueue() {
    setBusy(true);
    setError("");
    setWorkflowMessage("Enriching the next CPPP listing-only records...");
    try {
      const result = await api.enrichTenders("CPPP eProcure", 5, true);
      await loadAll();
      const outcome = [
        `${result.enriched} enriched`,
        result.handoff_required ? `${result.handoff_required} handoff` : "",
        result.failed ? `${result.failed} failed` : ""
      ].filter(Boolean).join(" · ");
      setWorkflowMessage(result.requested ? `CPPP enrichment finished: ${outcome}.` : "No CPPP listing-only records need enrichment right now.");
      window.setTimeout(() => setWorkflowMessage(""), 5200);
    } catch (err) {
      setError(err instanceof Error ? err.message : "CPPP enrichment failed");
      setWorkflowMessage("");
    } finally {
      setBusy(false);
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
          <NavButton active={tab === "copilot"} icon={<Sparkles size={18} />} label="Copilot" onClick={() => setTab("copilot")} />
          <NavButton active={tab === "vault"} icon={<ShieldCheck size={18} />} label="Vault" onClick={() => setTab("vault")} />
          <NavButton active={tab === "reports"} icon={<FileCheck2 size={18} />} label="Reports" onClick={() => setTab("reports")} />
          <NavButton active={tab === "admin"} icon={<Activity size={18} />} label="Admin" onClick={() => setTab("admin")} />
        </nav>
        <div className="sidebarFooter">
          <span>Field coverage</span>
          <strong>{metrics.average_data_quality_score}%</strong>
        </div>
      </aside>

      <section className="workspace">
        <header className="topbar">
          <div>
            <p className="eyebrow">{tabEyebrow(tab)}</p>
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

        <section className="contextBar" aria-label="Active bid context">
          <div className="contextBarIntro">
            <span>Working set</span>
            <strong>{selectedTender && selectedCompany ? "Ready for analysis" : "Choose a tender and bidder"}</strong>
          </div>
          <label className="contextSelect">
            <Building2 size={16} />
            <span>Bidder</span>
            <select
              aria-label="Active bidder"
              value={selectedCompany?.id ?? ""}
              onChange={(event) => setSelectedCompanyId(event.target.value ? Number(event.target.value) : null)}
              disabled={!companies.length}
            >
              {!companies.length ? <option value="">No companies</option> : null}
              {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
            </select>
          </label>
          <label className="contextSelect tenderContextSelect">
            <FileSearch size={16} />
            <span>Tender</span>
            <select
              aria-label="Active tender"
              value={selectedTender?.id ?? ""}
              onChange={(event) => setSelectedTenderId(event.target.value ? Number(event.target.value) : null)}
              disabled={!tenders.length}
            >
              {!tenders.length ? <option value="">No tenders</option> : null}
              {tenders.map((tender) => (
                <option key={tender.id} value={tender.id}>
                  {tender.reference_number || tender.tender_id} · {tender.title}
                </option>
              ))}
            </select>
          </label>
          <button className="contextCopilotButton" onClick={() => setTab("copilot")} disabled={!selectedTender || !selectedCompany}>
            <Sparkles size={16} />
            Ask Copilot
            <ChevronRight size={15} />
          </button>
        </section>

        {error ? (
          <div className="alert" role="alert">
            <AlertTriangle size={18} />
            <span>{error}</span>
            <button className="alertDismiss" onClick={() => setError("")} aria-label="Dismiss error">
              <X size={16} />
            </button>
          </div>
        ) : null}

        {tab !== "copilot" && tab !== "detail" ? (
          <section className="metricsGrid" aria-label="Platform metrics">
            <Metric label="Tenders indexed" value={metrics.tenders} icon={<Database size={18} />} tone="teal" />
            <Metric label="Enriched tenders" value={`${metrics.enriched_tenders}/${metrics.tenders}`} icon={<FileSearch size={18} />} tone="indigo" />
            <Metric label="Reports generated" value={metrics.reports} icon={<FileCheck2 size={18} />} tone="amber" />
            <Metric label="Avg match score" value={metrics.avg_match_score || "-"} icon={<Gauge size={18} />} tone="green" />
          </section>
        ) : null}

        {tab === "command" ? (
          <CommandCenter
            tenders={tenders}
            total={totalTenders}
            sources={sources}
            selectedTender={selectedTender}
            query={query}
            location={location}
            category={category}
            categories={categories}
            loading={loading}
            busy={busy}
            workflowMessage={workflowMessage}
            setQuery={setQuery}
            setLocation={setLocation}
            setCategory={setCategory}
            onSearch={loadAll}
            onEnrichCppp={enrichCpppQueue}
            onSelectTender={setSelectedTenderId}
            onOpenDetail={() => setTab("detail")}
          />
        ) : null}

        {tab === "copilot" ? <BidCopilot tender={selectedTender} company={selectedCompany} /> : null}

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
            onCreateCompany={createCompany}
            onAddDocument={addCompanyDocument}
            onUploadDocument={uploadCompanyDocument}
            busy={busy}
          />
        ) : null}
        {tab === "reports" ? <Reports reports={reports} tender={selectedTender} company={selectedCompany} latestReport={latestReport} /> : null}
        {tab === "admin" ? (
          <Admin
            companies={companies}
            reports={reports}
            runs={runs}
            metrics={metrics}
            sources={sources}
            sourceResults={sourceResults}
            productionReadiness={productionReadiness}
            partnerUsage={partnerUsage}
            onIngest={ingestSample}
            onSyncSources={syncSources}
            onDryRunSources={dryRunSources}
            onIngestSources={ingestConfiguredSources}
            importPayload={importPayload}
            onImportPayloadChange={setImportPayload}
            onImportTenderFeed={importTenderFeed}
            onDeleteCompany={deleteCompany}
            busy={busy}
          />
        ) : null}
      </section>
    </main>
  );
}

function tabTitle(tab: Tab) {
  return {
    command: "Tender Command Center",
    copilot: "Bid Copilot",
    detail: "Tender Detail Workspace",
    vault: "Company Document Vault",
    reports: "Bid Readiness Reports",
    admin: "Ingestion and Governance"
  }[tab];
}

function tabEyebrow(tab: Tab) {
  return {
    command: "Opportunity intelligence",
    copilot: "Grounded decision intelligence",
    detail: "Tender evidence workspace",
    vault: "Bidder evidence control",
    reports: "Readiness and audit trail",
    admin: "Platform operations"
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

const copilotStarterQuestions = [
  "Should we bid on this tender?",
  "What could disqualify us?",
  "Which documents are missing or weak?",
  "Build a 48-hour bid action plan."
];

function BidCopilot({ tender, company }: { tender?: Tender; company?: Company }) {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<BidCopilotResponse[]>([]);
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    setTurns([]);
    setQuestion("");
    setMessage("");
  }, [tender?.id, company?.id]);

  async function askCopilot(promptOverride?: string) {
    const prompt = (promptOverride ?? question).trim();
    if (!prompt || !tender || !company || asking) return;
    setAsking(true);
    setMessage("");
    try {
      const response = await api.askCopilot(tender.id, company.id, prompt);
      setTurns((current) => [...current, response]);
      setQuestion("");
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Copilot could not complete this analysis.");
    } finally {
      setAsking(false);
    }
  }

  if (!tender || !company) {
    return (
      <section className="panel copilotMissingContext">
        <div className="copilotGlyph"><BrainCircuit size={28} /></div>
        <h2>Copilot needs a working set</h2>
        <p>Create or select a company, then choose a tender from the command center.</p>
      </section>
    );
  }

  const promptOptions = turns.at(-1)?.suggested_questions ?? copilotStarterQuestions;

  return (
    <div className="copilotWorkspace">
      <section className="copilotHero">
        <div className="copilotHeroCopy">
          <div className="copilotGlyph" aria-hidden="true">
            <BrainCircuit size={27} />
            <span />
          </div>
          <div>
            <span className="copilotEyebrow"><Sparkles size={14} /> Evidence-grounded AI</span>
            <h2>Ask the bid before you bid.</h2>
            <p>Interrogate eligibility, evidence gaps, deadline risk, and the next best action without losing the audit trail.</p>
          </div>
        </div>
        <div className="copilotTrustStrip">
          <span><ShieldCheck size={15} /> Source-bound answers</span>
          <span><ListChecks size={15} /> Actionable output</span>
          <span><CheckCircle2 size={15} /> Human approval stays final</span>
        </div>
        <div className="copilotScopeGrid">
          <div>
            <span>Bidder</span>
            <strong>{company.name}</strong>
            <small>{company.industry || "General bidder"} · {company.years_experience} years</small>
          </div>
          <div>
            <span>Tender</span>
            <strong>{tender.reference_number || tender.tender_id}</strong>
            <small>{tender.title}</small>
          </div>
          <div>
            <span>Submission window</span>
            <strong>{tender.submission_deadline || "Needs extraction"}</strong>
            <small>{tender.data_quality_score}% source coverage</small>
          </div>
        </div>
      </section>

      <section className="copilotQuickPrompts" aria-label="Suggested Copilot questions">
        <span>Ask a decision question</span>
        <div>
          {promptOptions.slice(0, 4).map((prompt) => (
            <button key={prompt} onClick={() => askCopilot(prompt)} disabled={asking}>
              {prompt}
              <ChevronRight size={14} />
            </button>
          ))}
        </div>
      </section>

      <section className="copilotCanvas" aria-live="polite">
        {!turns.length ? (
          <div className="copilotWelcome">
            <div className="copilotWelcomeMark"><Sparkles size={22} /></div>
            <div>
              <strong>Your evidence brief will appear here</strong>
              <p>Every response includes the source signals, confidence, and an ordered action plan—so your team can verify the reasoning.</p>
            </div>
          </div>
        ) : null}

        {turns.map((turn, turnIndex) => (
          <article className="copilotTurn" key={`${turn.tender_id}-${turn.company_id}-${turnIndex}-${turn.question}`}>
            <header className="copilotTurnHeader">
              <div>
                <span>Question {String(turnIndex + 1).padStart(2, "0")}</span>
                <h3>{turn.question}</h3>
              </div>
              <div className="copilotMode">
                <span className={turn.llm_used ? "llm" : "grounded"}>{turn.llm_used ? "LLM assisted" : "Grounded engine"}</span>
                <strong>{turn.confidence}% confidence</strong>
              </div>
            </header>

            <div className="copilotDecisionGrid">
              <div className="copilotAnswerPanel">
                <span className="copilotSectionLabel"><BrainCircuit size={15} /> Decision brief</span>
                <p>{turn.answer}</p>
                <div className="copilotReviewNote">
                  {turn.review_required ? <AlertTriangle size={16} /> : <CheckCircle2 size={16} />}
                  <span>{turn.review_required ? "Human review is required before pricing or submission." : "No open review gate was detected in the current evidence."}</span>
                </div>
                <div className="copilotActions">
                  <span className="copilotSectionLabel"><ListChecks size={15} /> Recommended sequence</span>
                  <ol>
                    {turn.recommended_actions.map((action) => <li key={action}>{action}</li>)}
                  </ol>
                </div>
              </div>

              <aside className="evidenceTrail" aria-label="Evidence used by Copilot">
                <div className="evidenceTrailHeader">
                  <span>Evidence trail</span>
                  <strong>{turn.evidence.length} signals</strong>
                </div>
                {turn.evidence.map((item, index) => (
                  <article className={`evidenceSignal ${item.status}`} key={`${item.source_type}-${item.label}-${index}`}>
                    <div className="evidenceSignalNode">{copilotEvidenceIcon(item.source_type)}</div>
                    <div>
                      <span>{item.source_type}</span>
                      <strong>{item.label}</strong>
                      <p>{item.detail}</p>
                    </div>
                  </article>
                ))}
              </aside>
            </div>
          </article>
        ))}

        {asking ? (
          <div className="copilotThinking">
            <span /><span /><span />
            Reading the tender, bidder profile, and vault evidence…
          </div>
        ) : null}
      </section>

      <form
        className="copilotComposer"
        onSubmit={(event) => {
          event.preventDefault();
          askCopilot();
        }}
      >
        <div className="copilotComposerIcon"><Sparkles size={19} /></div>
        <textarea
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              askCopilot();
            }
          }}
          placeholder="Ask about eligibility, missing evidence, risk, or the next best action…"
          rows={2}
          maxLength={2000}
          aria-label="Ask Bid Copilot"
        />
        <button type="submit" disabled={asking || !question.trim()} aria-label="Send question to Bid Copilot">
          <ArrowUp size={18} />
        </button>
        <small>Ctrl/⌘ + Enter to send · Answers are advisory and evidence-bound</small>
      </form>
      {message ? <div className="copilotError" role="alert">{message}</div> : null}
    </div>
  );
}

function copilotEvidenceIcon(sourceType: BidCopilotResponse["evidence"][number]["source_type"]) {
  if (sourceType === "vault") return <ShieldCheck size={15} />;
  if (sourceType === "deadline") return <CalendarClock size={15} />;
  if (sourceType === "company") return <Building2 size={15} />;
  if (sourceType === "tender") return <FileSearch size={15} />;
  return <Gauge size={15} />;
}

function dataQualityLabel(tender: Tender) {
  if (tender.data_quality_label === "enriched") return "Enriched";
  if (tender.data_quality_label === "partial") return "Partial";
  return "Listing only";
}

function dataQualityClass(tender: Tender) {
  if (tender.data_quality_label === "enriched") return "success";
  if (tender.data_quality_label === "partial") return "watch";
  return "risk";
}

function CommandCenter(props: {
  tenders: Tender[];
  total: number;
  sources: TenderSource[];
  selectedTender?: Tender;
  query: string;
  location: string;
  category: string;
  categories: string[];
  loading: boolean;
  busy: boolean;
  workflowMessage: string;
  setQuery: (value: string) => void;
  setLocation: (value: string) => void;
  setCategory: (value: string) => void;
  onSearch: () => void;
  onEnrichCppp: () => void;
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
            <button className="secondaryButton" onClick={props.onSearch}>
              <Search size={16} />
              Search
            </button>
            <button className="primaryButton" onClick={props.onEnrichCppp} disabled={props.busy}>
              <FileSearch size={16} />
              Enrich CPPP
            </button>
          </div>
        </div>
        {props.workflowMessage ? <div className="workflowNotice">{props.workflowMessage}</div> : null}
        <div className="sourceStrip" aria-label="Configured tender sources">
          {props.sources.map((source) => (
            <article className={`sourceChip ${sourceHealthClass(source.health_status)}`} key={source.id}>
              <div>
                <strong>{source.name}</strong>
                <span>{acquisitionModeLabel(source.acquisition_mode)} · {sourceHealthLabel(source.health_status)}</span>
              </div>
              <b>{source.tender_count}</b>
            </article>
          ))}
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
                      <span className={`opportunityParse ${dataQualityClass(tender)}`}>
                        {dataQualityLabel(tender)} · {tender.data_quality_score}%
                      </span>
                    </div>
                    <strong>{tender.title}</strong>
                    <div className="opportunityFacts">
                      <span><MapPin size={13} />{tender.location || "India"}</span>
                      <span><CalendarClock size={13} />Last: {tender.submission_deadline || "Missing"}</span>
                      <span><Activity size={13} />Opens: {tender.bid_opening_date || "Missing"}</span>
                      <span><BadgeIndianRupee size={13} />{inr(tender.tender_value_inr)}</span>
                    </div>
                    <p>{tender.work_description || tender.product_category || `Missing: ${splitPipe(tender.missing_core_fields).join(", ") || "detail fields"}`}</p>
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
  const [cachedDocumentIndexes, setCachedDocumentIndexes] = useState<number[]>([]);
  const [cacheMessage, setCacheMessage] = useState("");
  const [cachingDocuments, setCachingDocuments] = useState(false);
  const [importingDocuments, setImportingDocuments] = useState(false);
  const [extractingClauseIndex, setExtractingClauseIndex] = useState<number | null>(null);
  const currentTender = tender;
  const tenderId = currentTender?.id ?? 0;
  const sourceDocuments = useMemo(
    () => (currentTender ? getSourceDocuments(currentTender) : []),
    [currentTender?.id, currentTender?.document_names, currentTender?.document_links, currentTender?.detail_url, currentTender?.source_url]
  );
  const cachedDocumentSet = useMemo(() => new Set(cachedDocumentIndexes), [cachedDocumentIndexes]);

  useEffect(() => {
    if (!currentTender) {
      setCachedDocumentIndexes([]);
      return undefined;
    }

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
  }, [currentTender, tenderId, sourceDocuments]);

  if (!currentTender) {
    return (
      <section className="panel">
        <p className="emptyState">Select a tender from the command center first.</p>
      </section>
    );
  }

  const activeTender = currentTender;
  const rawRequiredDocuments = splitPipe(activeTender.required_documents);
  const requiredDocuments = rawRequiredDocuments.filter(isBidEvidenceRequirement);
  const hiddenPortalFieldCount = Math.max(0, rawRequiredDocuments.length - requiredDocuments.length);
  const portalEntryUrl = getPortalEntryUrl(activeTender);
  const durableDetailUrl = getDurableDetailUrl(activeTender);
  const detailFields = [
    ["Reference", activeTender.reference_number],
    ["Tender ID", activeTender.tender_id],
    ["Buyer", activeTender.buyer_organisation],
    ["Department", activeTender.buyer_department],
    ["Tender type", activeTender.tender_type],
    ["Category", activeTender.product_category || activeTender.tender_category],
    ["Location", [activeTender.location, activeTender.pincode].filter(Boolean).join(" - ")],
    ["Tender value", inr(activeTender.tender_value_inr)],
    ["EMD", inr(activeTender.emd_amount_inr)],
    ["Tender fee", inr(activeTender.tender_fee_inr)],
    ["Published", activeTender.published_date],
    ["Submission deadline", activeTender.submission_deadline],
    ["Bid opening", activeTender.bid_opening_date],
    ["Work period", activeTender.period_of_work_days ? `${activeTender.period_of_work_days} days` : ""],
  ];
  const criticalDates = [
    ["Published", activeTender.published_date || "Needs detail extraction"],
    ["Last submission", activeTender.submission_deadline || "Missing from listing"],
    ["Bid opening", activeTender.bid_opening_date || "Missing from listing"],
  ];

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
    try {
      setCacheMessage(`Caching ${documentsToCache.length} source documents in this browser...`);
      const results = await Promise.allSettled(
        documentsToCache.map(async (document) => {
          await cacheOneSourceDocument(nextTender, document);
          return document.index;
        })
      );
      const cachedIndexes = results.flatMap((result) => (result.status === "fulfilled" ? [result.value] : []));
      setCachedDocumentIndexes((current) => Array.from(new Set([...current, ...cachedIndexes])));
      setCacheMessage(
        cachedIndexes.length === documentsToCache.length
          ? `${cachedIndexes.length} documents cached in this browser.`
          : `${cachedIndexes.length}/${documentsToCache.length} documents cached. NIC requires CAPTCHA for the remaining files—download them once and use Import official files.`
      );
    } finally {
      setCachingDocuments(false);
    }
  }

  async function refreshAndCacheDocuments() {
    setCacheMessage("Refreshing official session before browser caching...");
    const updated = await onRefreshDetail();
    if (updated) {
      if (updated.document_cache_status === "manual_upload_required") {
        setCacheMessage("NIC requires a human CAPTCHA for these files. Download them once from the official portal, then use Import official files here; TenderAI will keep them permanently.");
        return;
      }
      if (updated.document_cache_status === "unavailable") {
        setCacheMessage("Automatic document acquisition is unavailable. Use Import official files to create the permanent TenderAI copy.");
        return;
      }
      await cacheSourceDocuments(updated);
    } else {
      setCacheMessage("Official portal rejected live refresh. Use the portal search handoff, or try again after restarting the eProcure session.");
    }
  }

  async function importOfficialDocuments(files: File[]) {
    if (!files.length) return;
    setImportingDocuments(true);
    setCacheMessage(`Importing ${files.length} official file${files.length === 1 ? "" : "s"} into TenderAI storage...`);
    try {
      const result = await api.importTenderDocuments(activeTender.id, files);
      if (result.cached_document_names.length) {
        const importedNames = new Set(result.cached_document_names);
        const importedDocuments = getSourceDocuments(activeTender).filter((document) => importedNames.has(document.name));
        const cachedIndexes: number[] = [];
        for (const document of importedDocuments) {
          try {
            await cacheOneSourceDocument(activeTender, document);
            cachedIndexes.push(document.index);
          } catch {
            // The durable server copy succeeded; browser caching can be retried independently.
          }
        }
        setCachedDocumentIndexes((current) => Array.from(new Set([...current, ...cachedIndexes])));
      }
      const rejection = result.items.find((item) => item.status === "rejected");
      setCacheMessage(
        result.cached
          ? `${result.cached} official document${result.cached === 1 ? "" : "s"} stored permanently in TenderAI.${result.rejected ? ` ${result.rejected} file${result.rejected === 1 ? "" : "s"} rejected: ${rejection?.message ?? "filename mismatch"}` : ""}`
          : rejection?.message ?? "No uploaded filenames matched this tender's official document list."
      );
    } catch (err) {
      setCacheMessage(err instanceof Error ? err.message : "Official document import failed.");
    } finally {
      setImportingDocuments(false);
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
        const record = await cacheOneSourceDocument(activeTender, document);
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
    if (!openExternalUrl(activeTender.source_url, document.url)) {
      setCacheMessage("Source URL is not a supported http/https link.");
    }
  }

  async function extractSourceDocumentClauses(document: SourceDocument) {
    setExtractingClauseIndex(document.index);
    setCacheMessage(`Extracting bid clauses from ${document.name}...`);
    try {
      const result = await api.extractTenderDocumentClauses(activeTender.id, document.index);
      setCacheMessage(
        result.clauses_found
          ? `${result.clauses_found} clauses extracted from ${result.pages_extracted} pages. Run Check Match to use clause-level readiness.`
          : result.message
      );
    } catch (err) {
      setCacheMessage(err instanceof Error ? friendlyPortalDocumentError(err.message) : "Clause extraction needs a fresh official source document.");
    } finally {
      setExtractingClauseIndex(null);
    }
  }

  return (
    <div className="detailWorkspace">
      <section className="panel detailHeroPanel">
        <div className="detailHeroTop">
          <button className="secondaryButton" onClick={onBack}>
            Back to Queue
          </button>
          <div className="detailHeroActions">
            <a className="iconLink" href={durableDetailUrl || portalEntryUrl || "#"} target="_blank" rel="noopener noreferrer" title="Open official portal">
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

      <section className="criticalDateStrip" aria-label="Critical tender dates">
        {criticalDates.map(([label, value]) => (
          <div key={label}>
            <span>{label}</span>
            <strong className={value.toLowerCase().includes("missing") || value.toLowerCase().includes("needs") ? "missingValue" : ""}>
              {value}
            </strong>
          </div>
        ))}
      </section>

      <section className="extractionBanner">
        <div>
          <strong>{dataQualityLabel(tender)} tender record</strong>
          <span>
            {tender.missing_core_fields
              ? `Missing core fields: ${splitPipe(tender.missing_core_fields).join(", ")}. Run detail extraction before relying on match results.`
              : "Core tender fields are available for bid-readiness matching and portal handoff."}
          </span>
        </div>
        <span className={`pill ${dataQualityClass(tender)}`}>{tender.data_quality_score}% field coverage</span>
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
                <span>No bid evidence clauses are available yet. Run clause extraction on a source document, then check match again.</span>
              )}
              {hiddenPortalFieldCount ? <small className="fieldSuppressionNote">{hiddenPortalFieldCount} portal metadata fields hidden from evidence view.</small> : null}
            </div>
            <div>
              <div className="sourceDocumentHeader">
                <strong>Source documents</strong>
                <div className="sourceDocumentActions">
                  {portalEntryUrl ? (
                    <a className="miniButton" href={portalEntryUrl} target="_blank" rel="noopener noreferrer">
                      <ExternalLink size={14} />
                      Open portal
                    </a>
                  ) : null}
                  <label className="miniButton documentImportButton">
                    <UploadCloud size={14} />
                    {importingDocuments ? "Importing" : "Import official files"}
                    <input
                      type="file"
                      multiple
                      accept=".pdf,.xls,.xlsx,.doc,.docx,.zip"
                      disabled={importingDocuments}
                      onChange={(event) => {
                        const files = Array.from(event.currentTarget.files ?? []);
                        event.currentTarget.value = "";
                        void importOfficialDocuments(files);
                      }}
                    />
                  </label>
                  {sourceDocuments.some((item) => item.sessionBound) ? (
                    <button className="miniButton" onClick={refreshAndCacheDocuments} disabled={refreshing || cachingDocuments}>
                      <RefreshCw size={14} />
                      {refreshing || cachingDocuments ? "Refreshing" : "Sync documents"}
                    </button>
                  ) : null}
                </div>
              </div>
              {cacheMessage ? (
                <span className="sourceHint">{cacheMessage}</span>
              ) : sourceDocuments.some((item) => item.sessionBound) ? (
                <span className="sourceHint">TenderAI caches files automatically when allowed. If NIC asks for CAPTCHA, download once there and use Import official files (individual files or the packet ZIP).</span>
              ) : null}
              {sourceDocuments.length ? (
                sourceDocuments.slice(0, 16).map((item) => (
                  <div className="sourceDocItem" key={`${item.name}-${item.url}`}>
                    <button className={`sourceDocLink ${item.sessionBound ? "sessionBound" : ""}`} onClick={() => openSourceDocument(item)}>
                      <FileCheck2 size={15} />
                      <span>
                        <strong>{displaySourceDocumentName(item.name)}</strong>
                        {cachedDocumentSet.has(item.index) ? (
                          <small>Cached in this browser</small>
                        ) : item.sessionBound ? (
                          <small>{activeTender.document_cache_status === "manual_upload_required" ? "Import once after CAPTCHA" : "Available through TenderAI cache"}</small>
                        ) : item.downloadable ? (
                          <small>Ready to download</small>
                        ) : null}
                      </span>
                      {cachedDocumentSet.has(item.index) ? <Database size={14} /> : <ExternalLink size={14} />}
                    </button>
                    <button className="miniButton" onClick={() => extractSourceDocumentClauses(item)} disabled={extractingClauseIndex === item.index}>
                      <FileSearch size={14} />
                      {extractingClauseIndex === item.index ? "Reading" : "Clauses"}
                    </button>
                  </div>
                ))
              ) : (
                <span>No document filenames extracted yet.</span>
              )}
            </div>
          </div>
        </section>
      </div>

      <RfpResponsePanel tender={activeTender} company={company} />
    </div>
  );
}

function RfpResponsePanel({ tender, company }: { tender: Tender; company?: Company }) {
  const [question, setQuestion] = useState("");
  const [tone, setTone] = useState<RfpResponseDraft["tone"]>("technical");
  const [draft, setDraft] = useState<RfpResponseDraft | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [message, setMessage] = useState("");

  const defaultQuestion = `Describe your technical approach for ${tender.product_category || tender.title}. Include relevant statutory and document evidence.`;

  async function generateDraft() {
    if (!company) return;
    setDrafting(true);
    setMessage("");
    try {
      const result = await api.draftRfpResponse(tender.id, company.id, question.trim() || defaultQuestion, tone);
      setDraft(result);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Response draft failed.");
    } finally {
      setDrafting(false);
    }
  }

  async function copyDraft() {
    if (!draft?.draft) return;
    try {
      await navigator.clipboard.writeText(draft.draft);
      setMessage("Draft copied.");
    } catch {
      setMessage("Copy failed. Select the draft text manually.");
    } finally {
      window.setTimeout(() => setMessage(""), 2200);
    }
  }

  return (
    <section className="panel rfpPanel">
      <div className="panelHeader">
        <div>
          <h2>RFP Response Draft</h2>
          <span>Tailored technical wording using company profile, tender context, and vault evidence</span>
        </div>
        <div className="panelHeaderActions">
          {draft ? <span className="pill success">{draft.confidence}% draft confidence</span> : null}
          <button className="primaryButton" onClick={generateDraft} disabled={!company || drafting}>
            <ClipboardCheck size={17} />
            {drafting ? "Drafting..." : "Draft response"}
          </button>
        </div>
      </div>
      <div className="rfpGrid">
        <div className="rfpInputBlock">
          <label>
            RFP question or clarification
            <textarea
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              placeholder={defaultQuestion}
              rows={5}
            />
          </label>
          <label>
            Response tone
            <select value={tone} onChange={(event) => setTone(event.target.value as RfpResponseDraft["tone"])}>
              <option value="technical">Technical</option>
              <option value="formal">Formal</option>
              <option value="concise">Concise</option>
              <option value="compliance">Compliance-first</option>
            </select>
          </label>
          <div className="draftFacts">
            <span>Company: <b>{company?.name ?? "Select company"}</b></span>
            <span>Tender: <b>{tender.reference_number || tender.tender_id}</b></span>
          </div>
        </div>
        <div className="rfpOutputBlock">
          {draft ? (
            <>
              <div className="draftTopline">
                <strong>Generated draft</strong>
                <button className="miniButton" onClick={copyDraft}>
                  <Copy size={14} />
                  Copy
                </button>
              </div>
              <pre>{draft.draft}</pre>
              <div className="draftSupportGrid">
                <div>
                  <strong>Evidence used</strong>
                  {(draft.evidence_used.length ? draft.evidence_used : ["No directly matched evidence."]).map((item) => <span key={item}>{item}</span>)}
                </div>
                <div>
                  <strong>Before submission</strong>
                  {draft.follow_up_actions.map((item) => <span key={item}>{item}</span>)}
                </div>
              </div>
              {draft.assumptions.length ? <small>{draft.assumptions.join(" ")}</small> : null}
            </>
          ) : (
            <p className="emptyState">Paste an RFP question and generate a first draft. The output is intentionally review-first, not auto-submit text.</p>
          )}
          {message ? <span className="formMessage">{message}</span> : null}
        </div>
      </div>
    </section>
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
  const [exportingHandoff, setExportingHandoff] = useState(false);
  const officialUrl = getDurableDetailUrl(tender);
  const portalUrl = getPortalEntryUrl(tender);
  const transientDetailUrl = safeExternalUrl(tender.detail_url);
  const hasSessionBoundLinks = getSourceDocuments(tender).some((item) => item.sessionBound) || isSessionBoundUrl(transientDetailUrl);
  const requirements = requiredDocuments.length ? requiredDocuments : ["Refer official tender document for submission requirements"];
  const handoffMatches = requirements.slice(0, 6).map((requirement) => ({
    requirement,
    document: findVaultDocument(requirement, companyDocuments)
  }));
  const readyCount = handoffMatches.filter((item) => item.document?.status === "verified").length;

  async function exportManifest() {
    if (!company) return;
    setExportingHandoff(true);
    try {
      const handoffPackage = await api.portalHandoff(tender.id, company.id);
      const blob = new Blob([JSON.stringify(handoffPackage, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `tender-${tender.id}-portal-handoff.json`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
      setCopyMessage("Portal handoff package exported");
    } catch (err) {
      setCopyMessage(err instanceof Error ? err.message : "Portal handoff export failed");
    } finally {
      setExportingHandoff(false);
      window.setTimeout(() => setCopyMessage(""), 2200);
    }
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
              <span>We keep the stable portal entry and tender reference. NIC/eProcure DirectLinks expire server-side, so they are used only during live extraction and are not treated as durable user links.</span>
            </div>
          ) : null}
          {cacheMessage ? <div className="cacheNotice">{cacheMessage}</div> : null}
        </div>
        <div className="officialActions">
          <button className="secondaryButton" onClick={onRefreshDetail} disabled={refreshing}>
            <RefreshCw size={17} />
            {refreshing ? "Refreshing..." : "Refresh session"}
          </button>
          {officialUrl ? (
            <a className="secondaryButton" href={officialUrl} target="_blank" rel="noopener noreferrer">
              <ExternalLink size={17} />
              Official detail
            </a>
          ) : null}
          {portalUrl ? (
            <a className="secondaryButton" href={portalUrl} target="_blank" rel="noopener noreferrer">
              <Send size={17} />
              Open portal
            </a>
          ) : null}
          <button className="primaryButton" onClick={exportManifest} disabled={!company || exportingHandoff}>
            <PackageCheck size={17} />
            {exportingHandoff ? "Exporting..." : "Export bid pack"}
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
  return value.includes("session=") || value.includes("directlink");
}

function getDurableDetailUrl(tender: Tender) {
  const detailUrl = safeExternalUrl(tender.detail_url);
  if (!detailUrl || isSessionBoundUrl(detailUrl)) return "";
  return detailUrl;
}

function getPortalEntryUrl(tender: Tender) {
  return safeExternalUrl(tender.source_url, tender.detail_url);
}

const nonEvidenceRequirementPatterns = [
  "designed developed and hosted",
  "national informatics centre",
  "independent external monitor",
  "document download",
  "sale start date",
  "sale end date",
  "bid submission start",
  "bid submission end",
  "is multi currency allowed",
  "multi currency allowed",
  "emd exemption allowed",
  "emd fee type",
  "emd percentage",
  "emd payable to",
  "emd payable at",
  "tender fee payable",
  "payment mode",
  "remarks",
  "as per nit"
];

const evidenceRequirementSignals = [
  "gst",
  "pan",
  "epfo",
  "epf",
  "esic",
  "esi",
  "turnover",
  "financial",
  "itr",
  "balance sheet",
  "experience",
  "similar work",
  "completion",
  "performance",
  "emd",
  "earnest money",
  "bid security",
  "tender fee",
  "boq",
  "price bid",
  "registration",
  "license",
  "licence",
  "affidavit",
  "undertaking",
  "declaration",
  "bank",
  "cheque",
  "solvency",
  "power of attorney",
  "authorization",
  "authorisation",
  "dsc",
  "digital signature",
  "iso",
  "msme",
  "udyam",
  "oem",
  "maf",
  "blacklist",
  "labour"
];

function isBidEvidenceRequirement(value: string) {
  const text = normalizeForMatch(value);
  if (!text) return false;
  if (nonEvidenceRequirementPatterns.some((pattern) => text.includes(pattern))) return false;
  return evidenceRequirementSignals.some((signal) => text.includes(signal));
}

function displaySourceDocumentName(value: string) {
  const cleaned = value.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  if (!cleaned) return "Source document";
  return cleaned.length > 52 ? `${cleaned.slice(0, 49)}...` : cleaned;
}

function documentValidationLabel(verdict: CompanyDocumentValidation["verdict"]) {
  const labels: Record<CompanyDocumentValidation["verdict"], string> = {
    matched: "Matched",
    filename_match: "Filename match",
    mismatch: "Mismatch",
    needs_file: "Needs file",
    needs_review: "Needs review"
  };
  return labels[verdict];
}

function documentValidationClass(verdict: CompanyDocumentValidation["verdict"]) {
  if (verdict === "matched") return "success";
  if (verdict === "filename_match" || verdict === "needs_review" || verdict === "needs_file") return "watch";
  return "risk";
}

function documentValidationMessage(result: CompanyDocumentValidation) {
  if (result.verdict === "matched") {
    return `AI check passed: ${result.detected_type} matched ${result.document_type} at ${result.confidence}% confidence.`;
  }
  if (result.verdict === "filename_match") {
    return `AI check found filename signals for ${result.document_type}, but no file text was verified.`;
  }
  if (result.verdict === "needs_file") {
    return "AI check needs an uploaded file to validate document content.";
  }
  if (result.verdict === "mismatch") {
    return `AI check mismatch: expected ${result.document_type}, detected ${result.detected_type}.`;
  }
  return "AI check needs reviewer confirmation before this document is treated as verified.";
}

function friendlyPortalDocumentError(message: string) {
  const text = message.toLowerCase();
  if (text.includes("stale_session") || text.includes("official portal challenge")) {
    return "TenderAI could not renew the official document session. Try Refresh documents again; the portal may be temporarily unavailable.";
  }
  if (text.includes("no text") || text.includes("ocr")) {
    return "This source file has no extractable text yet. Use a text-layer PDF or OCR-backed upload for clause extraction.";
  }
  return message || "Clause extraction needs a fresh official source document.";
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
  onDocumentsChange,
  onCreateCompany,
  onAddDocument,
  onUploadDocument,
  busy
}: {
  companies: Company[];
  documents: CompanyDocument[];
  selectedCompany?: Company;
  onSelectCompany: (id: number) => void;
  onDocumentsChange: (documents: CompanyDocument[]) => void;
  onCreateCompany: (payload: CompanyCreate) => Promise<Company | undefined>;
  onAddDocument: (payload: CompanyDocumentCreate) => Promise<CompanyDocument | undefined>;
  onUploadDocument: (payload: { document_type: string; status: string; confidence: number; file: File }) => Promise<CompanyDocument | undefined>;
  busy: boolean;
}) {
  const [activeDocumentId, setActiveDocumentId] = useState<number | null>(documents[0]?.id ?? null);
  const [companyDraft, setCompanyDraft] = useState<CompanyCreate>({
    name: "",
    legal_name: "",
    industry: "",
    location: "",
    annual_turnover_inr: "",
    years_experience: 0,
    certifications: "",
    capabilities: ""
  });
  const [newDocument, setNewDocument] = useState<CompanyDocumentCreate>({
    document_type: "",
    file_name: "",
    status: "verified",
    confidence: 0.9
  });
  const [draft, setDraft] = useState<CompanyDocumentUpdate>({
    document_type: "",
    file_name: "",
    status: "verified",
    confidence: 0.9
  });
  const [savingDocument, setSavingDocument] = useState(false);
  const [documentMessage, setDocumentMessage] = useState("");
  const [onboardingMessage, setOnboardingMessage] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [validation, setValidation] = useState<CompanyDocumentValidation | null>(null);
  const [validatingDocumentId, setValidatingDocumentId] = useState<number | null>(null);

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
    setValidation(null);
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

  async function submitCompany() {
    setOnboardingMessage("");
    const created = await onCreateCompany(companyDraft);
    if (!created) return;
    setCompanyDraft({
      name: "",
      legal_name: "",
      industry: "",
      location: "",
      annual_turnover_inr: "",
      years_experience: 0,
      certifications: "",
      capabilities: ""
    });
    setOnboardingMessage(`${created.name} onboarded. Add vault documents next.`);
  }

  async function submitDocument() {
    setDocumentMessage("");
    const created = selectedFile
      ? await onUploadDocument({
          document_type: newDocument.document_type,
          status: newDocument.status || "verified",
          confidence: newDocument.confidence ?? 0.9,
          file: selectedFile
        })
      : await onAddDocument(newDocument);
    if (!created) return;
    setActiveDocumentId(created.id);
    setNewDocument({
      document_type: "",
      file_name: "",
      status: "verified",
      confidence: 0.9
    });
    setSelectedFile(null);
    setDocumentMessage(`${created.document_type} ${created.storage_path ? "uploaded and" : ""} added to the vault.`);
  }

  async function openStoredDocument(document: CompanyDocument) {
    if (!selectedCompany) return;
    setDocumentMessage("");
    if (!document.storage_path) {
      setDocumentMessage("No uploaded file is attached to this metadata-only document. Upload a file to enable View.");
      return;
    }
    try {
      const response = await api.downloadCompanyDocument(selectedCompany.id, document.id);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (err) {
      setDocumentMessage(err instanceof Error ? err.message : "Stored file could not be opened.");
    }
  }

  async function validateStoredDocument(document: CompanyDocument) {
    if (!selectedCompany) return;
    setValidatingDocumentId(document.id);
    setDocumentMessage("");
    try {
      const result = await api.validateCompanyDocument(selectedCompany.id, document.id);
      setValidation(result);
      const refreshed = await api.documents(selectedCompany.id);
      onDocumentsChange(refreshed);
      setDocumentMessage(documentValidationMessage(result));
    } catch (err) {
      setDocumentMessage(err instanceof Error ? err.message : "AI document check failed.");
    } finally {
      setValidatingDocumentId(null);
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
        <div className="onboardingBox">
          <div className="panelHeader compactHeader">
            <div>
              <h2>Onboard Bidder</h2>
              <span>Create a second demo company and test match scoring against its own vault.</span>
            </div>
          </div>
          <div className="onboardingFields">
            <label>
              Company name
              <input
                value={companyDraft.name}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, name: event.target.value }))}
                placeholder="Shakti Facilities Pvt Ltd"
              />
            </label>
            <label>
              Industry
              <input
                value={companyDraft.industry}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, industry: event.target.value }))}
                placeholder="Facility Management"
              />
            </label>
            <label>
              Location
              <input
                value={companyDraft.location}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, location: event.target.value }))}
                placeholder="Mumbai"
              />
            </label>
            <label>
              Annual turnover
              <input
                value={companyDraft.annual_turnover_inr}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, annual_turnover_inr: event.target.value }))}
                placeholder="120000000"
              />
            </label>
            <label>
              Experience years
              <input
                type="number"
                min="0"
                value={companyDraft.years_experience ?? 0}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, years_experience: Number(event.target.value) || 0 }))}
              />
            </label>
            <label>
              Certifications
              <input
                value={companyDraft.certifications}
                onChange={(event) => setCompanyDraft((current) => ({ ...current, certifications: event.target.value }))}
                placeholder="GST, EPFO, ISO 9001"
              />
            </label>
          </div>
          <button className="primaryButton full" onClick={submitCompany} disabled={busy || !companyDraft.name.trim()}>
            <Building2 size={17} />
            Create Company
          </button>
          {onboardingMessage ? <span className="formMessage">{onboardingMessage}</span> : null}
        </div>
      </section>
      <section className="panel wide">
        <div className="panelHeader">
          <div>
            <h2>Verified Documents</h2>
            <span>Used by bid-readiness checks and report provenance</span>
          </div>
          <span className="pill success">{documents.length} active</span>
        </div>
        <div className="documentCreateBox">
          <div className="documentEditorHeader">
            <div>
              <h3>Add Evidence Document</h3>
              <span>{selectedCompany ? `Attach to ${selectedCompany.name}` : "Create or select a company first"}</span>
            </div>
          </div>
          <div className="editorFields">
            <label>
              Document type
              <input
                value={newDocument.document_type}
                onChange={(event) => setNewDocument((current) => ({ ...current, document_type: event.target.value }))}
                placeholder="GST Registration"
              />
            </label>
            <label>
              File name or selected file
              <input
                value={newDocument.file_name}
                onChange={(event) => setNewDocument((current) => ({ ...current, file_name: event.target.value }))}
                placeholder={selectedFile?.name || "gst_registration_2026.pdf"}
                disabled={Boolean(selectedFile)}
              />
            </label>
            <label>
              Review status
              <select value={newDocument.status} onChange={(event) => setNewDocument((current) => ({ ...current, status: event.target.value }))}>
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
                value={Math.round((newDocument.confidence ?? 0) * 100)}
                onChange={(event) =>
                  setNewDocument((current) => ({
                    ...current,
                    confidence: Math.max(0, Math.min(100, Number(event.target.value) || 0)) / 100
                  }))
                }
              />
            </label>
            <label className="fileInputLabel">
              Evidence file
              <input
                type="file"
                onChange={(event) => {
                  const file = event.target.files?.[0] ?? null;
                  setSelectedFile(file);
                  if (file) {
                    setNewDocument((current) => ({ ...current, file_name: file.name }));
                  }
                }}
              />
              <span>{selectedFile ? `${selectedFile.name} · ${Math.round(selectedFile.size / 1024)} KB` : "Choose PDF, image, Excel, Word, or text evidence"}</span>
            </label>
          </div>
          <button
            className="secondaryButton"
            onClick={submitDocument}
            disabled={busy || !selectedCompany || !newDocument.document_type.trim() || (!newDocument.file_name.trim() && !selectedFile)}
          >
            <UploadCloud size={17} />
            {selectedFile ? "Upload Document" : "Add Metadata"}
          </button>
          {documentMessage ? <span className="formMessage">{documentMessage}</span> : null}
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
                <button className="secondaryButton" onClick={() => openStoredDocument(activeDocument)}>
                  <ExternalLink size={17} />
                  View document
                </button>
                <button className="secondaryButton" onClick={() => validateStoredDocument(activeDocument)} disabled={validatingDocumentId === activeDocument.id}>
                  <ShieldCheck size={17} />
                  {validatingDocumentId === activeDocument.id ? "Checking..." : "AI check"}
                </button>
                {documentMessage ? <span>{documentMessage}</span> : null}
              </div>
              {validation && validation.document_id === activeDocument.id ? (
                <div className={`validationPanel ${documentValidationClass(validation.verdict)}`}>
                  <div>
                    <strong>{documentValidationLabel(validation.verdict)}</strong>
                    <span>{validation.confidence}% confidence · expected {validation.expected_type} · detected {validation.detected_type}</span>
                  </div>
                  <div className="validationSignals">
                    <span>Filename {validation.filename_score}%</span>
                    <span>Content {validation.content_score}%</span>
                    {validation.signals.slice(0, 5).map((signal) => <span key={signal}>{signal}</span>)}
                  </div>
                  {validation.warnings.length ? <small>{validation.warnings.join(" ")}</small> : null}
                  {validation.extracted_text_preview ? <p>{validation.extracted_text_preview}</p> : null}
                </div>
              ) : null}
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
                <div className="documentCardActions">
                  <button className="miniButton" onClick={() => openStoredDocument(document)}>
                    <ExternalLink size={14} />
                    View
                  </button>
                  <button className="miniButton" onClick={() => validateStoredDocument(document)} disabled={validatingDocumentId === document.id}>
                    <ShieldCheck size={14} />
                    {validatingDocumentId === document.id ? "Checking" : "AI check"}
                  </button>
                  <button className="miniButton" onClick={() => setActiveDocumentId(document.id)}>
                    <Pencil size={15} />
                    Edit
                  </button>
                </div>
              </div>
              <strong>{document.document_type}</strong>
              <span>{document.file_name}</span>
              <small>{Math.round(document.confidence * 100)}% confidence · {statusLabel(document.status)} · {document.storage_path ? "stored locally" : "metadata only"}</small>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}

function Reports({ reports, tender, company, latestReport }: { reports: MatchReport[]; tender?: Tender; company?: Company; latestReport?: MatchReport }) {
  const scoreBreakdown = latestReport?.score_breakdown ?? {};
  const automation = latestReport?.automation_summary;
  const [exportMessage, setExportMessage] = useState("");
  const [shortlist, setShortlist] = useState<TenderShortlist | null>(null);
  const [gaps, setGaps] = useState<DocumentGapAnalytics | null>(null);

  useEffect(() => {
    if (!company?.id) {
      setShortlist(null);
      setGaps(null);
      return undefined;
    }
    let cancelled = false;
    Promise.all([api.shortlist(company.id, 6), api.documentGaps(company.id, 30)])
      .then(([shortlistData, gapData]) => {
        if (cancelled) return;
        setShortlist(shortlistData);
        setGaps(gapData);
      })
      .catch(() => {
        if (cancelled) return;
        setShortlist(null);
        setGaps(null);
      });
    return () => {
      cancelled = true;
    };
  }, [company?.id, reports.length]);

  async function exportBrief() {
    if (!latestReport) return;
    try {
      const markdown = await api.reportBrief(latestReport.id);
      const blob = new Blob([markdown], { type: "text/markdown" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `tenderai-report-${latestReport.id}.md`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
      setExportMessage("Readiness brief exported");
    } catch (err) {
      setExportMessage(err instanceof Error ? err.message : "Brief export failed");
    } finally {
      window.setTimeout(() => setExportMessage(""), 2400);
    }
  }

  return (
    <div className="twoColumn">
      <section className="panel">
        <div className="panelHeader">
          <div>
            <h2>Latest Report</h2>
            <span>{company?.name ?? "No company selected"}</span>
          </div>
          {latestReport ? (
            <div className="panelHeaderActions">
              <button className="secondaryButton" onClick={exportBrief}>
                <FileCheck2 size={16} />
                Export brief
              </button>
              <Score score={latestReport.score} />
            </div>
          ) : null}
        </div>
        {exportMessage ? <div className="workflowNotice">{exportMessage}</div> : null}
        {latestReport ? (
          <>
            <div className="readinessStatus">
              <CheckCircle2 size={20} />
              <strong>{statusLabel(latestReport.eligibility_status)}</strong>
              <span>Deadline risk: {latestReport.deadline_risk}</span>
            </div>
            {automation ? (
              <div className="automationSummary">
                <div>
                  <span>Automation confidence</span>
                  <strong>{automation.automation_confidence}%</strong>
                </div>
                <div>
                  <span>Ready</span>
                  <strong>{automation.ready_requirements}/{automation.total_requirements}</strong>
                </div>
                <div>
                  <span>Review</span>
                  <strong>{automation.review_requirements}</strong>
                </div>
                <div>
                  <span>Blockers</span>
                  <strong>{automation.critical_blockers}</strong>
                </div>
              </div>
            ) : null}
            {automation?.recommended_next_step ? (
              <div className="nextStep">
                <ClipboardCheck size={18} />
                <span>
                  {automation.recommended_next_step}
                  {latestReport.monetization_signal ? ` · ${latestReport.monetization_signal.replaceAll("_", " ")}` : ""}
                </span>
              </div>
            ) : null}
            {latestReport.ai_assist ? (
              <div className="aiRevenuePanel">
                <div>
                  <span>AI mode</span>
                  <strong>{latestReport.ai_assist.analysis_mode.replaceAll("_", " ")}</strong>
                  <small>{latestReport.ai_assist.ai_confidence}% confidence · {latestReport.ai_assist.llm_used ? "LLM assisted" : "rules fallback"}</small>
                </div>
                <p>{latestReport.ai_assist.executive_summary}</p>
              </div>
            ) : null}
            {latestReport.monetization_signal_details ? (
              <div className="aiRevenuePanel revenue">
                <div>
                  <span>Classic Tender upsell</span>
                  <strong>{latestReport.monetization_signal_details.upsell_type}</strong>
                  <small>{latestReport.monetization_signal_details.suggested_price_band} · {latestReport.monetization_signal_details.bid_support_revenue_opportunity} opportunity</small>
                </div>
                <p>{latestReport.monetization_signal_details.sales_copy}</p>
              </div>
            ) : null}
            {latestReport.red_flags.length ? (
              <div className="redFlagList">
                {latestReport.red_flags.map((item) => (
                  <span key={item}>
                    <AlertTriangle size={14} />
                    {item}
                  </span>
                ))}
              </div>
            ) : null}
            <ReportBlock label="Missing documents" value={latestReport.missing_documents || "No critical missing documents detected."} />
            <ReportBlock label="Weak evidence" value={latestReport.weak_documents || "No weak evidence flagged by current rules."} />
            <ReportBlock label="Recommendations" value={latestReport.recommendations} />
            <ReportBlock label="Source provenance" value={latestReport.source_provenance} />
            <ReportBlock label="Audit fingerprint" value={latestReport.readiness_fingerprint || "Not available"} />
            <div className="scoreBreakdown">
              <strong>Score calculation</strong>
              {Object.entries(scoreBreakdown).map(([key, value]) => (
                <div key={key}>
                  <span>{key.replaceAll("_", " ")}</span>
                  <meter min="0" max={key === "document_coverage" ? 38 : key === "financial_fit" || key === "company_profile" ? 18 : key === "deadline_window" ? 14 : 12} value={value} />
                  <b>{value}</b>
                </div>
              ))}
            </div>
            {latestReport.score_rationale.length ? (
              <div className="rationaleList">
                {latestReport.score_rationale.map((item) => (
                  <span key={item}>{item}</span>
                ))}
              </div>
            ) : null}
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
        {(shortlist || gaps) ? (
          <div className="buyerInsightGrid">
            {shortlist ? (
              <div className="buyerInsightBlock">
                <strong>Bidder Shortlist</strong>
                <span>{shortlist.go_count} go · {shortlist.review_count} review · {shortlist.no_go_count} no-go</span>
                {shortlist.items.slice(0, 4).map((item) => (
                  <article className="buyerInsightRow" key={item.tender_id}>
                    <Score score={item.score} />
                    <div>
                      <b>{item.title}</b>
                      <span>{item.monetization_signal.replaceAll("_", " ")} · {item.critical_blockers} blockers</span>
                    </div>
                  </article>
                ))}
              </div>
            ) : null}
            {gaps ? (
              <div className="buyerInsightBlock">
                <strong>Document Gap Upsell</strong>
                <span>{gaps.recommended_bundle}</span>
                {gaps.top_gaps.slice(0, 4).map((item) => (
                  <article className="gapInsightRow" key={item.evidence}>
                    <b>{item.evidence}</b>
                    <span>{item.missing_count} missing · {item.weak_count} weak · {item.monetization_signal.replaceAll("_", " ")}</span>
                  </article>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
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
        {latestReport?.bid_plan.length ? (
          <div className="bidPlan">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Bid Action Plan</h2>
                <span>Owner-ready work order generated from tender requirements</span>
              </div>
            </div>
            {latestReport.bid_plan.map((item) => (
              <article className={`planRow ${item.status}`} key={item.step_id}>
                <b>{item.priority}</b>
                <div>
                  <strong>{item.action}</strong>
                  <span>{item.reason}</span>
                </div>
                <small>{item.owner}</small>
              </article>
            ))}
          </div>
        ) : null}
        {latestReport?.requirement_matrix.length ? (
          <div className="requirementMatrix">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Compliance Work Order</h2>
                <span>Requirement IDs, risk severity, evidence status, and next action</span>
              </div>
            </div>
            {latestReport.requirement_matrix.slice(0, 14).map((item) => (
              <article className={`requirementRow ${item.status}`} key={item.requirement_id}>
                <div>
                  <strong>{item.requirement_id}</strong>
                  <span>{item.requirement}</span>
                </div>
                <div>
                  <b>{item.matched_document || "No mapped evidence"}</b>
                  <span>
                    {item.threshold_inr ? `Threshold INR ${inr(String(item.threshold_inr))}. ` : ""}
                    {item.period ? `${item.period}. ` : ""}
                    {item.action_required}
                  </span>
                  {item.evidence_needed.length ? <span>Evidence: {item.evidence_needed.join(", ")}</span> : null}
                </div>
                <small>{item.owner} · {item.disqualification_risk.replaceAll("_", " ")}</small>
              </article>
            ))}
          </div>
        ) : null}
        {latestReport?.bid_pack_manifest.length ? (
          <div className="manifestList">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Bid Pack Manifest</h2>
                <span>Portal upload readiness for mapped evidence</span>
              </div>
            </div>
            {latestReport.bid_pack_manifest.slice(0, 10).map((item) => (
              <article className={`manifestRow ${item.readiness}`} key={item.requirement_id}>
                <PackageCheck size={16} />
                <div>
                  <strong>{item.document_name}</strong>
                  <span>{item.requirement_id} · {item.source.replaceAll("_", " ")}</span>
                </div>
                <small>{item.readiness.replaceAll("_", " ")}</small>
              </article>
            ))}
          </div>
        ) : null}
        {latestReport?.evidence_matrix.length ? (
          <div className="evidenceMatrix">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Evidence Matrix</h2>
                <span>Requirement-to-vault mapping used by the latest score</span>
              </div>
            </div>
            {latestReport.evidence_matrix.map((item) => (
              <article className={`evidenceRow ${item.status}`} key={item.requirement}>
                <div>
                  <strong>{item.requirement}</strong>
                  <span>{item.reason}</span>
                </div>
                <div>
                  <b>{item.matched_document || "No mapped document"}</b>
                  <small>{item.document_status || item.status} · {item.confidence}%</small>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <div className="emptyState">No extracted document requirements are available for this report yet. Run tender detail extraction, then check match again.</div>
        )}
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

function sourceHealthLabel(status: string) {
  const labels: Record<string, string> = {
    reachable: "Reachable",
    unknown: "Not probed",
    disabled_source: "Disabled",
    manual_required: "Manual feed",
    no_records: "No rows",
    failed: "Failed",
    blocked_captcha: "CAPTCHA",
    blocked_blocked: "Blocked",
    blocked_rate_limited: "Rate limited",
    blocked_stale_session: "Stale session",
    blocked_empty_payload: "Empty payload"
  };
  return labels[status] ?? status.replaceAll("_", " ");
}

function sourceHealthClass(status: string) {
  if (status === "reachable") return "success";
  if (status === "manual_required" || status === "disabled_source" || status === "unknown" || status === "no_records") return "watch";
  return "risk";
}

function readinessStatusClass(status: "pass" | "warn" | "fail") {
  if (status === "pass") return "success";
  if (status === "warn") return "watch";
  return "risk";
}

function acquisitionModeLabel(mode: string) {
  return mode.replaceAll("_", " ");
}

function acquisitionModeIcon(mode: string) {
  if (mode.includes("public")) return <Globe2 size={16} />;
  if (mode.includes("operator") || mode.includes("manual")) return <Inbox size={16} />;
  return <CircleSlash size={16} />;
}

function Admin({
  companies,
  reports,
  runs,
  metrics,
  sources,
  sourceResults,
  productionReadiness,
  partnerUsage,
  importPayload,
  onIngest,
  onSyncSources,
  onDryRunSources,
  onIngestSources,
  onImportPayloadChange,
  onImportTenderFeed,
  onDeleteCompany,
  busy
}: {
  companies: Company[];
  reports: MatchReport[];
  runs: ScraperRun[];
  metrics: Metrics;
  sources: TenderSource[];
  sourceResults: SourceRun[];
  productionReadiness: ProductionReadiness | null;
  partnerUsage: PartnerUsageSummary | null;
  importPayload: string;
  onIngest: () => void;
  onSyncSources: () => void;
  onDryRunSources: () => void;
  onIngestSources: () => void;
  onImportPayloadChange: (value: string) => void;
  onImportTenderFeed: () => void;
  onDeleteCompany: (companyId: number, confirmName: string) => Promise<CompanyDeletion | undefined>;
  busy: boolean;
}) {
  const [deleteTarget, setDeleteTarget] = useState<Company | null>(null);
  const [deleteConfirmation, setDeleteConfirmation] = useState("");
  const [companyMessage, setCompanyMessage] = useState("");
  const automaticSources = sources.filter((source) => source.enabled && source.acquisition_mode.startsWith("public"));
  const fallbackSources = sources.filter((source) => !source.enabled || !source.acquisition_mode.startsWith("public"));
  const readinessChecks = productionReadiness?.checks ?? [];
  const failedChecks = readinessChecks.filter((check) => check.status === "fail").length;
  const warningChecks = readinessChecks.filter((check) => check.status === "warn").length;

  useEffect(() => {
    if (!deleteTarget) return undefined;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) {
        setDeleteTarget(null);
        setDeleteConfirmation("");
      }
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [deleteTarget, busy]);

  function openDeleteDialog(company: Company) {
    setDeleteTarget(company);
    setDeleteConfirmation("");
    setCompanyMessage("");
  }

  async function confirmCompanyDeletion() {
    if (!deleteTarget || deleteConfirmation !== deleteTarget.name) return;
    const result = await onDeleteCompany(deleteTarget.id, deleteConfirmation);
    if (!result) return;
    setCompanyMessage(
      `${result.company_name} deleted · ${result.documents_deleted} document(s) · ${result.reports_deleted} report(s) removed.`
    );
    setDeleteTarget(null);
    setDeleteConfirmation("");
  }

  return (
    <div className="adminStack">
      <section className="panel readinessPanel">
        <div className="panelHeader">
          <div>
            <h2>Market Readiness</h2>
            <span>{productionReadiness ? `${productionReadiness.environment} · ${readinessChecks.length} checks` : "Loading deployment checks"}</span>
          </div>
          <span className={`pill ${productionReadiness?.status === "market_ready" ? "success" : "risk"}`}>
            {productionReadiness?.status.replaceAll("_", " ") ?? "checking"}
          </span>
        </div>
        <div className="readinessSummaryGrid">
          <div>
            <span>Blocking issues</span>
            <strong>{failedChecks}</strong>
          </div>
          <div>
            <span>Warnings</span>
            <strong>{warningChecks}</strong>
          </div>
          <div>
            <span>API key gate</span>
            <strong>{productionReadiness?.api_key_auth_required ? "On" : "Off"}</strong>
          </div>
        </div>
        <div className="readinessCheckGrid">
          {readinessChecks.map((check) => (
            <article className={`readinessCheck ${readinessStatusClass(check.status)}`} key={check.key}>
              <div>
                {check.status === "pass" ? <CheckCircle2 size={17} /> : <AlertTriangle size={17} />}
                <strong>{check.label}</strong>
              </div>
              <span>{check.detail}</span>
              {check.remediation ? <small>{check.remediation}</small> : null}
              <b>{check.status}</b>
            </article>
          ))}
        </div>
      </section>
      <section className="panel companyGovernancePanel">
        <div className="panelHeader">
          <div>
            <h2>Company Governance</h2>
            <span>Manage bidder profiles, report history, and vault retention</span>
          </div>
          <span className="pill">{companies.length} {companies.length === 1 ? "company" : "companies"}</span>
        </div>
        {companyMessage ? <div className="workflowNotice">{companyMessage}</div> : null}
        {companies.length ? (
          <div className="adminCompanyList">
            {companies.map((company) => {
              const companyReportCount = reports.filter((report) => report.company_id === company.id).length;
              const initials = company.name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
              return (
                <article className="adminCompanyRow" key={company.id}>
                  <div className="companyMonogram" aria-hidden="true">{initials || "CO"}</div>
                  <div className="adminCompanyIdentity">
                    <strong>{company.name}</strong>
                    <span>{company.legal_name || company.industry || "General bidder"}</span>
                  </div>
                  <div className="adminCompanyFact">
                    <span>Location</span>
                    <strong>{company.location || "Not set"}</strong>
                  </div>
                  <div className="adminCompanyFact">
                    <span>Reports</span>
                    <strong>{companyReportCount}</strong>
                  </div>
                  <button className="dangerGhostButton" onClick={() => openDeleteDialog(company)} disabled={busy}>
                    <Trash2 size={16} />
                    Delete
                  </button>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="emptyState adminCompanyEmpty">
            <Building2 size={21} />
            <span>No company profiles remain. Create one in the Vault to run bidder-specific analysis.</span>
          </div>
        )}
      </section>
      <section className="panel partnerTelemetryPanel">
        <div className="panelHeader">
          <div>
            <h2>Buyer API Telemetry</h2>
            <span>{partnerUsage ? `${partnerUsage.total_requests} readiness checks · ${partnerUsage.unique_buyers} buyer account(s)` : "No partner usage loaded"}</span>
          </div>
          <span className="pill success">audit ledger</span>
        </div>
        <div className="partnerTelemetryGrid">
          <div>
            <span>Total checks</span>
            <strong>{partnerUsage?.total_requests ?? 0}</strong>
          </div>
          <div>
            <span>High revenue leads</span>
            <strong>{partnerUsage?.high_revenue_opportunities ?? 0}</strong>
          </div>
          <div>
            <span>Avg score</span>
            <strong>{partnerUsage?.avg_score || "-"}</strong>
          </div>
          <div>
            <span>Hours saved</span>
            <strong>{partnerUsage?.estimated_hours_saved ?? 0}</strong>
          </div>
        </div>
        {partnerUsage?.latest_requests.length ? (
          <div className="partnerUsageList">
            {partnerUsage.latest_requests.slice(0, 6).map((item) => (
              <article className="partnerUsageItem" key={item.id}>
                <div>
                  <strong>{item.buyer_account_id || "Unassigned buyer"}</strong>
                  <span>{item.tender_reference || item.partner_reference} · {item.integration_surface.replaceAll("_", " ")}</span>
                </div>
                <div>
                  <b>{item.score}</b>
                  <span>{item.critical_blockers} blockers · {item.bid_support_revenue_opportunity} revenue</span>
                </div>
                <small>{item.request_id}</small>
              </article>
            ))}
          </div>
        ) : (
          <div className="emptyState">No partner API calls recorded yet. Run a Classic Tender partner readiness check to populate the buyer telemetry ledger.</div>
        )}
      </section>
      <div className="twoColumn">
        <section className="panel">
          <div className="panelHeader">
            <div>
              <h2>Acquisition Controls</h2>
              <span>Public calls first, operator feed when portals block automation</span>
            </div>
          </div>
          <button className="primaryButton full" onClick={onDryRunSources} disabled={busy}>
            <FileSearch size={18} />
            Probe Source Registry
          </button>
          <button className="secondaryButton full" onClick={onIngest} disabled={busy}>
            <RefreshCw size={18} />
            Run Demo Seed Ingestion
          </button>
          <div className="sourceControlGrid">
            <button className="secondaryButton full" onClick={onSyncSources} disabled={busy}>
              <Database size={17} />
              Sync Source Registry
            </button>
            <button className="primaryButton full" onClick={onIngestSources} disabled={busy}>
              <UploadCloud size={17} />
              Ingest Public Enabled Sources
            </button>
          </div>
          <div className="sourceCoverageGrid">
            <div>
              <span>Automatic candidates</span>
              <strong>{automaticSources.length}</strong>
            </div>
            <div>
              <span>Fallback channels</span>
              <strong>{fallbackSources.length}</strong>
            </div>
          </div>
          <div className="importControl">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Operator Feed</h2>
                <span>Paste normalized JSON from official alerts, CSV, email, or partner feed</span>
              </div>
            </div>
            <textarea
              className="importTextarea"
              value={importPayload}
              onChange={(event) => onImportPayloadChange(event.target.value)}
              placeholder='{"source_name":"Operator Tender Feed","source_url":"https://eprocure.gov.in/eprocure/app","records":[{"title":"Tender title","reference_number":"REF/2026/001","detail_url":"https://eprocure.gov.in/eprocure/app"}]}'
              rows={7}
              spellCheck={false}
            />
            <button className="secondaryButton full" onClick={onImportTenderFeed} disabled={busy || !importPayload.trim()}>
              <UploadCloud size={17} />
              Import Operator Feed
            </button>
          </div>
          <div className="governanceList">
            <span><ShieldCheck size={16} /> Source links preserved</span>
            <span><ShieldCheck size={16} /> No CAPTCHA solving or proxy bypass</span>
            <span><ShieldCheck size={16} /> Blocked sources fail closed</span>
            <span><ShieldCheck size={16} /> Operator imports keep provenance</span>
          </div>
        </section>
        <section className="panel wide">
          <div className="panelHeader">
            <div>
              <h2>Source Acquisition Map</h2>
              <span>{metrics.reachable_sources}/{metrics.source_count} reachable · {metrics.manual_sources} fallback · {metrics.blocked_sources} blocked</span>
            </div>
          </div>
          <div className="sourceMap">
            {sources.map((source) => (
              <article className={`sourceCard ${sourceHealthClass(source.health_status)}`} key={source.id}>
                <div className="sourceCardHeader">
                  <div>
                    <strong>{source.name}</strong>
                    <span>{source.url}</span>
                  </div>
                  <span className={`pill ${sourceHealthClass(source.health_status)}`}>{sourceHealthLabel(source.health_status)}</span>
                </div>
                <div className="sourceModeRow">
                  <span>{acquisitionModeIcon(source.acquisition_mode)} {acquisitionModeLabel(source.acquisition_mode)}</span>
                  <span><Database size={16} /> {source.document_strategy.replaceAll("_", " ")}</span>
                  <span>{source.enabled ? "enabled" : "disabled"}</span>
                </div>
                <div className="sourceCardFacts">
                  <span>Last found: <b>{source.last_records_found}</b></span>
                  <span>Frequency: <b>{source.frequency}</b></span>
                  <span>Adapter: <b>{source.adapter}</b></span>
                </div>
                {source.operator_action ? <p>{source.operator_action}</p> : null}
                {source.last_error ? <small>{source.last_error}</small> : source.notes ? <small>{source.notes}</small> : null}
              </article>
            ))}
          </div>
          {sourceResults.length ? (
            <div className="sourceResultList">
              <div className="panelHeader compactHeader">
                <div>
                  <h2>Latest Probe Results</h2>
                  <span>Public extraction estimate and fallback routing</span>
                </div>
              </div>
              {sourceResults.map((result) => (
                <article className={`sourceResult ${sourceHealthClass(result.source_health)}`} key={`${result.source_name}-${result.url}`}>
                  <div className="sourceResultTop">
                    <div>
                      <strong>{result.source_name}</strong>
                      <span>{sourceHealthLabel(result.source_health)} · {acquisitionModeLabel(result.acquisition_mode)}</span>
                    </div>
                    <span className={`pill ${sourceHealthClass(result.source_health)}`}>{result.records_found} records</span>
                  </div>
                  <div className="sourceStats">
                    <span>{result.records_found} found</span>
                    <span>{result.records_inserted} inserted</span>
                    <span>{result.duplicates} duplicates</span>
                  </div>
                  {result.error_message ? <p>{result.error_message}</p> : null}
                  {result.operator_action ? <p>{result.operator_action}</p> : null}
                  {result.sample.slice(0, 3).map((item) => (
                    <small key={`${result.source_name}-${item.detail_url}`}>{item.title || item.reference_number}</small>
                  ))}
                </article>
              ))}
            </div>
          ) : null}
          <div className="runHistoryPanel">
            <div className="panelHeader compactHeader">
              <div>
                <h2>Ingestion Run History</h2>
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
          </div>
        </section>
      </div>
      {deleteTarget ? (
        <div
          className="modalBackdrop"
          onMouseDown={(event) => {
            if (event.currentTarget === event.target && !busy) {
              setDeleteTarget(null);
              setDeleteConfirmation("");
            }
          }}
        >
          <section
            className="confirmDialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-company-title"
            aria-describedby="delete-company-description"
          >
            <header className="confirmDialogHeader">
              <div className="dangerIcon"><Trash2 size={20} /></div>
              <div>
                <span>Permanent admin action</span>
                <h2 id="delete-company-title">Delete {deleteTarget.name}?</h2>
              </div>
              <button
                className="dialogClose"
                onClick={() => {
                  setDeleteTarget(null);
                  setDeleteConfirmation("");
                }}
                disabled={busy}
                aria-label="Close deletion dialog"
              >
                <X size={18} />
              </button>
            </header>
            <p id="delete-company-description" className="confirmDialogCopy">
              This removes the company profile, its match reports, vault metadata, and local uploaded files. Existing bid workspaces are preserved but detached from the company.
            </p>
            <div className="deletionImpactGrid">
              <div><span>Reports</span><strong>{reports.filter((report) => report.company_id === deleteTarget.id).length}</strong></div>
              <div><span>Vault evidence</span><strong>All linked</strong></div>
              <div><span>Audit record</span><strong>Retained</strong></div>
            </div>
            <div className="deletionWarning">
              <AlertTriangle size={17} />
              <span>This action cannot be undone from the portal.</span>
            </div>
            <label className="deleteConfirmationLabel">
              Type <strong>{deleteTarget.name}</strong> to confirm
              <input
                autoFocus
                value={deleteConfirmation}
                onChange={(event) => setDeleteConfirmation(event.target.value)}
                placeholder={deleteTarget.name}
                autoComplete="off"
              />
            </label>
            <footer className="confirmDialogActions">
              <button
                className="secondaryButton"
                onClick={() => {
                  setDeleteTarget(null);
                  setDeleteConfirmation("");
                }}
                disabled={busy}
              >
                Keep company
              </button>
              <button
                className="dangerButton"
                onClick={confirmCompanyDeletion}
                disabled={busy || deleteConfirmation !== deleteTarget.name}
              >
                <Trash2 size={16} />
                {busy ? "Deleting…" : "Delete permanently"}
              </button>
            </footer>
          </section>
        </div>
      ) : null}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
