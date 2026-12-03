import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import { adaptPartnerReadiness, BidReadinessWidget } from "../src";
import {
  defineTenderAIWidget,
  TENDER_AI_EVENTS,
  TENDER_AI_WIDGET_TAG,
  type TenderAIReadinessElement
} from "../src/element";
import type { ReadinessResult } from "../src/types";

const result: ReadinessResult = {
  tender: { reference: "GEM/42", title: "Medical equipment supply" },
  score: 68,
  decision: "review",
  summary: "One critical document needs review.",
  automationConfidence: 92,
  requirements: [
    {
      id: "FIN-01",
      title: "Minimum annual turnover",
      status: "weak",
      severity: "critical",
      evidence: "Audited statement FY24",
      action: "Upload a CA certificate.",
      citations: [
        {
          label: "Eligibility criteria",
          page: 12,
          clause: "4.1",
          url: "https://buyer.example/tender.pdf#page=12",
          excerpt: "Average annual turnover must exceed the stated threshold."
        }
      ]
    }
  ],
  primaryAction: { id: "bid-pack", label: "Prepare bid pack" }
};

describe("BidReadinessWidget", () => {
  it("renders source-cited requirements and emits the primary action", async () => {
    const user = userEvent.setup();
    const onPrimaryAction = vi.fn();
    render(<BidReadinessWidget data={result} onPrimaryAction={onPrimaryAction} />);

    expect(screen.getByRole("heading", { name: "Medical equipment supply" })).toBeInTheDocument();
    expect(screen.getByText("68")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Minimum annual turnover/i }));
    const source = screen.getByRole("link", { name: /Open source/i });
    expect(source).toHaveAttribute("href", "https://buyer.example/tender.pdf#page=12");
    expect(source).toHaveAttribute("rel", "noopener noreferrer");

    await user.click(screen.getByRole("button", { name: "Prepare bid pack" }));
    expect(onPrimaryAction).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "bid-pack", tenderReference: "GEM/42" })
    );
  });

  it("renders Hindi interface labels", () => {
    render(<BidReadinessWidget config={{ locale: "hi" }} data={result} />);
    expect(screen.getByText("समीक्षा ज़रूरी")).toBeInTheDocument();
    expect(screen.getByText("प्रमाण रजिस्टर")).toBeInTheDocument();
  });

  it("shows all non-result states", () => {
    const { rerender } = render(<BidReadinessWidget state="loading" />);
    expect(screen.getByText("Checking bid readiness")).toBeInTheDocument();
    rerender(<BidReadinessWidget error={{ retryable: false }} state="error" />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    rerender(<BidReadinessWidget state="empty" />);
    expect(screen.getByText("No readiness report yet")).toBeInTheDocument();
  });
});

describe("partner response adapter", () => {
  it("maps API requirement source metadata into a citation", () => {
    const adapted = adaptPartnerReadiness(
      {
        partner_reference: "T-100",
        score: 81,
        eligibility_status: "Review",
        ai_assist: { executive_summary: "Review one item." },
        requirement_matrix: [
          {
            requirement_id: "REQ-1",
            requirement: "Valid OEM authorisation",
            status: "matched",
            severity: "critical",
            source_field: "Technical schedule",
            source_page: 8,
            source_text: "OEM authorisation is mandatory."
          }
        ]
      },
      { tender: { title: "Supply contract" } }
    );

    expect(adapted.requirements[0]?.citations[0]).toEqual(
      expect.objectContaining({ label: "Technical schedule", page: 8 })
    );
  });

  it("merges immutable enterprise evidence into the ledger deterministically", async () => {
    const sourceText = '<script>alert("not executable")</script> Annual turnover must be INR 2.5 crore.';
    const pageEvidence = {
      analysis_id: "dan_page",
      source_object_id: "obj_a_page",
      clause_id: "CLAUSE-PAGE",
      requirement_type: "financial_turnover",
      label: "Turnover threshold",
      canonical_document: "turnover",
      source_text: sourceText,
      severity: "critical",
      confidence: 0.98,
      thresholds: [
        {
          amount_inr: 25_000_000,
          comparator: "gte",
          currency: "INR",
          raw_text: "INR 2.5 crore"
        }
      ],
      evidence_needed: ["Audited financial statements"],
      requires_human_review: false,
      review_flags: [],
      citation_precision: "exact",
      citation: {
        source_document: "conditions.pdf",
        page_number: 12,
        sheet_name: "",
        row_start: null,
        row_end: null,
        table_index: null,
        paragraph_index: null,
        extraction_method: "pymupdf",
        approximate_page: false,
        reference: "conditions.pdf#page=12"
      }
    };
    const sheetEvidence = {
      ...pageEvidence,
      analysis_id: "dan_sheet",
      source_object_id: "obj_b_sheet",
      clause_id: "CLAUSE-SHEET",
      requires_human_review: true,
      review_flags: ["engine_requires_human_review"],
      citation: {
        source_document: "eligibility.xlsx",
        page_number: null,
        sheet_name: "Eligibility",
        row_start: 4,
        row_end: 5,
        table_index: 1,
        paragraph_index: null,
        extraction_method: "xlsx_xml",
        approximate_page: false,
        reference: "eligibility.xlsx#sheet=Eligibility&table=1&row=4-5"
      }
    };
    const basePayload = {
      partner_reference: "T-CITED-100",
      score: 91,
      eligibility_status: "Go",
      requirement_matrix: [
        {
          requirement_id: "FIN-001",
          requirement_type: "financial_turnover",
          requirement: "Minimum annual turnover",
          status: "matched",
          severity: "critical",
          matched_document: "FY24 audited statement",
          action_required: "Retain the verified statement in the bid pack."
        }
      ],
      enterprise_evidence: {
        version: "enterprise-evidence-v1",
        review_flags: [
          {
            analysis_id: "dan_sheet",
            source_object_id: "obj_b_sheet",
            clause_id: "",
            code: "analysis_warning"
          }
        ],
        evidence: [sheetEvidence, pageEvidence, pageEvidence]
      }
    };
    const forward = adaptPartnerReadiness(basePayload);
    const reverse = adaptPartnerReadiness({
      ...basePayload,
      enterprise_evidence: {
        ...basePayload.enterprise_evidence,
        evidence: [pageEvidence, pageEvidence, sheetEvidence]
      }
    });

    expect(forward.requirements).toEqual(reverse.requirements);
    expect(forward.requirements).toHaveLength(1);
    const requirement = forward.requirements[0];
    expect(requirement).toEqual(
      expect.objectContaining({
        id: "FIN-001",
        status: "matched",
        evidence: "FY24 audited statement",
        reviewRequired: true,
        reviewFlags: ["analysis_warning", "engine_requires_human_review"],
        sourceObjectIds: ["obj_a_page", "obj_b_sheet"]
      })
    );
    expect(requirement?.thresholds).toEqual([
      {
        amountInr: 25_000_000,
        comparator: "gte",
        currency: "INR",
        rawText: "INR 2.5 crore"
      }
    ]);
    expect(requirement?.citations).toHaveLength(2);
    expect(requirement?.citations[0]).toEqual(
      expect.objectContaining({
        label: "conditions.pdf",
        page: 12,
        reference: "conditions.pdf#page=12",
        sourceObjectId: "obj_a_page",
        excerpt: sourceText
      })
    );
    expect(requirement?.citations[1]).toEqual(
      expect.objectContaining({
        label: "eligibility.xlsx",
        sheet: "Eligibility",
        rowStart: 4,
        rowEnd: 5,
        table: 1,
        clause: "sheet Eligibility · row 4–5 · table 1",
        reference: "eligibility.xlsx#sheet=Eligibility&table=1&row=4-5",
        sourceObjectId: "obj_b_sheet"
      })
    );

    const user = userEvent.setup();
    render(<BidReadinessWidget data={forward} />);
    await user.click(screen.getByRole("button", { name: /Minimum annual turnover/i }));
    expect(screen.getByText(/Human review: review the document-analysis warning; verify the extracted clause/))
      .toBeInTheDocument();
    expect(document.querySelector(".tai-citation-excerpt script")).toBeNull();
    expect(screen.getAllByText(sourceText, { exact: false })).toHaveLength(2);
  });

  it("adds overlay-only clauses without inventing a citation for uncited evidence", () => {
    const adapted = adaptPartnerReadiness({
      score: 40,
      eligibility_status: "Review",
      requirement_matrix: [],
      enterprise_evidence: {
        evidence: [
          {
            analysis_id: "dan_emd",
            source_object_id: "obj_emd",
            clause_id: "CLAUSE-EMD",
            requirement_type: "emd",
            label: "EMD / bid security",
            source_text: "EMD of INR 5,000 is mandatory.",
            severity: "critical",
            confidence: 0.99,
            thresholds: [
              { amount_inr: 5_000, comparator: "eq", currency: "INR", raw_text: "INR 5,000" }
            ],
            evidence_needed: ["EMD payment proof"],
            requires_human_review: false,
            review_flags: [],
            citation_precision: "exact",
            citation: {
              source_document: "fees.pdf",
              page_number: 3,
              extraction_method: "pymupdf",
              approximate_page: false,
              reference: "fees.pdf#page=3"
            }
          },
          {
            analysis_id: "dan_uncited",
            source_object_id: "obj_uncited",
            clause_id: "CLAUSE-UNCITED",
            requirement_type: "technical_eligibility",
            label: "Experience requirement",
            source_text: "Prior experience is required.",
            severity: "critical",
            confidence: 0.7,
            thresholds: [],
            evidence_needed: ["Completion certificate"],
            requires_human_review: true,
            review_flags: ["missing_source_citation"],
            citation_precision: "missing",
            citation: {
              source_document: "",
              reference: ""
            }
          }
        ]
      }
    });

    expect(adapted.requirements.map(({ id }) => id)).toEqual(["CLAUSE-EMD", "CLAUSE-UNCITED"]);
    expect(adapted.requirements[0]).toEqual(
      expect.objectContaining({
        status: "unknown",
        reviewRequired: false,
        thresholds: [
          { amountInr: 5_000, comparator: "eq", currency: "INR", rawText: "INR 5,000" }
        ]
      })
    );
    expect(adapted.requirements[0]?.citations[0]).toEqual(
      expect.objectContaining({ label: "fees.pdf", page: 3, sourceObjectId: "obj_emd" })
    );
    expect(adapted.requirements[1]).toEqual(
      expect.objectContaining({
        status: "weak",
        reviewRequired: true,
        reviewFlags: ["missing_source_citation"],
        citations: []
      })
    );
  });

  it("unwraps the immutable v1 snapshot envelope and preserves audit metadata", () => {
    const adapted = adaptPartnerReadiness({
      replayed: false,
      snapshot: {
        public_id: "snap_01J2W6R18Q",
        request_id: "request-immutable-1",
        tender_reference: "EXT-900",
        company_reference: "Example Bidder",
        created_at: "2026-07-10T10:00:00Z",
        response: {
          score: 74,
          eligibility_status: "Review",
          ai_assist: { executive_summary: "Resolve the remaining evidence gap." },
          requirement_matrix: []
        }
      }
    });

    expect(adapted).toEqual(
      expect.objectContaining({
        requestId: "request-immutable-1",
        updatedAt: "2026-07-10T10:00:00Z"
      })
    );
    expect(adapted.tender).toEqual(
      expect.objectContaining({ reference: "EXT-900", buyer: "Example Bidder" })
    );
  });

  it("also accepts the direct snapshot returned by the v1 snapshot GET endpoint", () => {
    const adapted = adaptPartnerReadiness({
      public_id: "snap_direct_1",
      request_id: "request-direct-1",
      tender_reference: "EXT-DIRECT",
      company_reference: "Direct Bidder",
      output_sha256: "a".repeat(64),
      created_at: "2026-07-10T11:00:00Z",
      response: {
        score: 88,
        eligibility_status: "Go",
        ai_assist: { executive_summary: "Evidence is ready for final review." },
        requirement_matrix: []
      }
    });

    expect(adapted.score).toBe(88);
    expect(adapted.requestId).toBe("request-direct-1");
    expect(adapted.tender.reference).toBe("EXT-DIRECT");
  });
});

describe("custom element", () => {
  it("renders in Shadow DOM and dispatches a composed CTA event", async () => {
    defineTenderAIWidget();
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    element.data = result;
    const listener = vi.fn();
    element.addEventListener(TENDER_AI_EVENTS.primaryAction, listener);
    await act(async () => {
      document.body.append(element);
    });

    await waitFor(() => {
      expect(element.shadowRoot?.querySelector(".tai-primary-button")).toBeTruthy();
    });
    const shadow = within(element.shadowRoot as unknown as HTMLElement);
    await userEvent.click(shadow.getByRole("button", { name: "Prepare bid pack" }));

    expect(listener).toHaveBeenCalledOnce();
    const event = listener.mock.calls[0]?.[0] as CustomEvent;
    expect(event.composed).toBe(true);
    expect(event.detail.actionId).toBe("bid-pack");
    await act(async () => {
      element.remove();
    });
  });
});
