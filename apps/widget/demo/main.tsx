import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";

import { BidReadinessWidget } from "../src";
import type { ReadinessResult, WidgetState } from "../src";
import "./demo.css";

const sampleResult: ReadinessResult = {
  tender: {
    reference: "GEM/2026/B/6140927",
    title: "Integrated facility management for district hospitals",
    buyer: "Department of Health Services"
  },
  score: 72,
  decision: "review",
  summary:
    "Four core requirements are supported. Turnover evidence and the EMD instrument need reviewer action before the bid can proceed.",
  automationConfidence: 91,
  updatedAt: "2026-07-10T09:20:00+05:30",
  requestId: "req_01J2W6R18Q",
  fingerprint: "9d147b80bb2a4f21",
  primaryAction: { id: "assisted-pack", label: "Prepare assisted bid pack" },
  requirements: [
    {
      id: "FIN-002",
      title: "Average annual turnover of ₹4.5 crore during the last three financial years",
      status: "weak",
      severity: "critical",
      evidence: "FY 2023–24 audited financial statement",
      action: "Add FY 2024–25 figures and obtain a CA-certified turnover statement.",
      confidence: 96,
      citations: [
        {
          label: "Eligibility criteria",
          page: 18,
          clause: "4.2(b)",
          url: "https://example.com/tender/GEM-2026-B-6140927#page=18",
          excerpt: "The bidder shall demonstrate average annual turnover of not less than INR 4.50 crore."
        }
      ]
    },
    {
      id: "TEC-004",
      title: "One completed similar hospital-services contract in the previous five years",
      status: "matched",
      severity: "critical",
      evidence: "Apollo District Hospital completion certificate · verified 08 Jul 2026",
      action: "Reviewer to confirm contract scope before final submission.",
      confidence: 93,
      citations: [
        {
          label: "Technical eligibility",
          page: 21,
          clause: "5.1",
          excerpt: "At least one similar completed work for a government hospital is required."
        }
      ]
    },
    {
      id: "EMD-001",
      title: "EMD of ₹9,00,000 through bank guarantee or online transfer",
      status: "missing",
      severity: "critical",
      action: "Assign finance owner and issue the instrument no later than 15 July.",
      confidence: 99,
      citations: [
        {
          label: "Bid data sheet",
          page: 7,
          clause: "BDS 12",
          excerpt: "Bid security: INR 9,00,000, valid for 180 days from bid opening."
        }
      ]
    },
    {
      id: "DOC-011",
      title: "Valid EPFO and ESIC registration certificates",
      status: "matched",
      severity: "secondary",
      evidence: "EPFO_Registration.pdf · ESIC_Certificate.pdf",
      action: "No action required.",
      confidence: 89,
      citations: [
        {
          label: "Document checklist",
          page: 43,
          clause: "Annexure 6",
          excerpt: "Upload current EPFO and ESIC registration certificates."
        }
      ]
    }
  ]
};

const states: WidgetState[] = ["result", "loading", "error", "empty"];

function Demo() {
  const [state, setState] = useState<WidgetState>("result");
  const [locale, setLocale] = useState<"en" | "hi">("en");
  const [notice, setNotice] = useState("Waiting for an action…");

  return (
    <main className="demo-page">
      <header className="demo-topbar">
        <a className="demo-wordmark" href="#top" aria-label="TenderAI widget demo home">
          <span>TA</span> TenderAI / partner lab
        </a>
        <span className="demo-build">WIDGET BUILD · 0.1.0</span>
      </header>

      <section className="demo-intro" id="top">
        <div>
          <p className="demo-kicker">Embedded decision support</p>
          <h1>Every bid decision should leave an evidence trail.</h1>
          <p>
            A compact, source-cited readiness surface designed to sit beside an existing tender listing—not replace it.
          </p>
        </div>
        <div className="demo-controls" aria-label="Widget demo controls">
          <div>
            <span className="demo-control-label">State</span>
            <div className="demo-segmented">
              {states.map((value) => (
                <button
                  aria-pressed={state === value}
                  key={value}
                  onClick={() => setState(value)}
                  type="button"
                >
                  {value}
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="demo-control-label">Language</span>
            <div className="demo-segmented">
              <button aria-pressed={locale === "en"} onClick={() => setLocale("en")} type="button">EN</button>
              <button aria-pressed={locale === "hi"} onClick={() => setLocale("hi")} type="button">हिं</button>
            </div>
          </div>
        </div>
      </section>

      <section className="demo-workspace" aria-label="Partner portal preview">
        <aside className="demo-tender-context">
          <p className="demo-context-label">LIVE PARTNER SURFACE</p>
          <h2>Integrated facility management for district hospitals</h2>
          <dl>
            <div><dt>Authority</dt><dd>Department of Health Services</dd></div>
            <div><dt>Submission</dt><dd>22 Jul 2026 · 15:00 IST</dd></div>
            <div><dt>Estimated value</dt><dd>₹18.4 crore</dd></div>
            <div><dt>Reference</dt><dd>GEM/2026/B/6140927</dd></div>
          </dl>
          <div className="demo-documents">
            <span>Bid document.pdf</span>
            <span>Corrigendum 02.pdf</span>
            <span>Price schedule.xlsx</span>
          </div>
        </aside>

        <div className="demo-widget-column">
          <BidReadinessWidget
            config={{
              brand: { name: "ProcureDesk Intelligence" },
              locale,
              showPoweredBy: true,
              theme: { accentColor: "#4f46e5" }
            }}
            data={sampleResult}
            error={{ retryable: true }}
            onCitationOpen={(detail) => {
              setNotice(`Citation event · ${detail.requirementId}`);
              return false;
            }}
            onPrimaryAction={(detail) => setNotice(`CTA event · ${detail.actionId}`)}
            onRetry={() => {
              setNotice("Retry event received");
              setState("loading");
            }}
            state={state}
          />
          <p className="demo-event-log" role="status">{notice}</p>
        </div>
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Demo />
  </StrictMode>
);
