import { act, waitFor } from "@testing-library/react";
import { vi } from "vitest";

import {
  defineTenderAIWidget,
  TENDER_AI_EVENTS,
  TENDER_AI_WIDGET_TAG,
  type TenderAIReadinessElement
} from "../src/element";

const TOKEN = "eyJhbGciOiJIUzI1NiJ9.widget-session.signature";
const PARTNER_RESPONSE = {
  partner_reference: "EXT-001",
  score: 83,
  eligibility_status: "Review",
  ai_assist: { executive_summary: "Review one cited requirement." },
  automation_summary: { automation_confidence: 94 },
  requirement_matrix: []
};

function immutableEnvelope() {
  return {
    snapshot: {
      public_id: "snap_01J2W6R18Q",
      request_id: "widget-report-1",
      tender_reference: "EXT-001",
      company_reference: "External Bidder",
      created_at: "2026-07-10T10:00:00Z",
      response: PARTNER_RESPONSE
    }
  };
}

function jsonResponse(
  payload: unknown,
  options: { url: string; redirected?: boolean; type?: ResponseType }
): Response {
  const text = JSON.stringify(payload);
  return {
    headers: new Headers({
      "content-length": String(new TextEncoder().encode(text).byteLength),
      "content-type": "application/json"
    }),
    ok: true,
    redirected: options.redirected ?? false,
    status: 200,
    text: async () => text,
    type: options.type ?? "basic",
    url: options.url
  } as Response;
}

async function append(element: TenderAIReadinessElement): Promise<void> {
  await act(async () => {
    document.body.append(element);
  });
}

async function remove(element: TenderAIReadinessElement): Promise<void> {
  await act(async () => {
    element.remove();
  });
}

describe("browser report transport", () => {
  beforeAll(() => defineTenderAIWidget());

  it("preserves the credential-free BFF flow", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(PARTNER_RESPONSE, { url: "https://partner.example/public/reports/42" })
    );
    vi.stubGlobal("fetch", fetchMock);
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    element.setAttribute("data-url", "https://partner.example/public/reports/42");
    await append(element);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(init.credentials).toBe("omit");
    expect(init.redirect).toBe("error");
    expect(init.headers).toEqual({ Accept: "application/json" });
    await waitFor(() => expect(element.state).toBe("result"));
    await remove(element);
  });

  it("keeps a session token memory-only and sends it to the exact configured API origin", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(immutableEnvelope(), {
        url: "https://api.tenderai.example/api/v1/snapshots/snap_01J2W6R18Q"
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    const ready = vi.fn();
    element.addEventListener(TENDER_AI_EVENTS.ready, ready);
    element.apiOrigin = "https://api.tenderai.example";
    element.sessionToken = TOKEN;
    element.setAttribute(
      "data-url",
      "https://api.tenderai.example/api/v1/snapshots/snap_01J2W6R18Q"
    );
    await append(element);

    await waitFor(() => expect(element.state).toBe("result"));
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(init.headers).toEqual({
      Accept: "application/json",
      Authorization: `Bearer ${TOKEN}`
    });
    expect(init.redirect).toBe("error");
    expect(element.outerHTML).not.toContain(TOKEN);
    expect(element.getAttributeNames()).not.toContain("session-token");
    expect((element as unknown as Record<string, unknown>).sessionToken).toBeUndefined();
    expect(JSON.stringify((ready.mock.calls[0]?.[0] as CustomEvent).detail)).not.toContain(TOKEN);
    await remove(element);
  });

  it("never sends a session token to a different request origin", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    const errorEvent = vi.fn();
    element.addEventListener(TENDER_AI_EVENTS.error, errorEvent);
    element.apiOrigin = "https://api.tenderai.example";
    element.sessionToken = TOKEN;
    element.setAttribute("data-url", "https://attacker.example/report/42");
    await append(element);

    await waitFor(() => expect(element.state).toBe("error"));
    expect(fetchMock).not.toHaveBeenCalled();
    expect((errorEvent.mock.calls[0]?.[0] as CustomEvent).detail).toEqual({
      code: "unsafe_session_origin"
    });
    expect(JSON.stringify((errorEvent.mock.calls[0]?.[0] as CustomEvent).detail)).not.toContain(TOKEN);
    await remove(element);
  });

  it("rejects redirected authenticated responses", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(immutableEnvelope(), {
        redirected: true,
        url: "https://api.tenderai.example/api/v1/snapshots/other"
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    element.apiOrigin = "https://api.tenderai.example";
    element.sessionToken = TOKEN;
    element.setAttribute(
      "data-url",
      "https://api.tenderai.example/api/v1/snapshots/snap_01J2W6R18Q"
    );
    await append(element);

    await waitFor(() => expect(element.state).toBe("error"));
    expect(element.error?.code).toBe("report_load_failed");
    await remove(element);
  });

  it("rejects response-origin drift even without a redirect flag", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(immutableEnvelope(), {
        url: "https://cdn.example/snapshots/snap_01J2W6R18Q"
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    element.apiOrigin = "https://api.tenderai.example";
    element.sessionToken = TOKEN;
    element.setAttribute(
      "data-url",
      "https://api.tenderai.example/api/v1/snapshots/snap_01J2W6R18Q"
    );
    await append(element);

    await waitFor(() => expect(element.state).toBe("error"));
    expect(element.error?.code).toBe("report_load_failed");
    await remove(element);
  });

  it("requires the API origin to be configured before token assignment", () => {
    const element = document.createElement(TENDER_AI_WIDGET_TAG) as TenderAIReadinessElement;
    expect(() => {
      element.sessionToken = TOKEN;
    }).toThrow("Configure apiOrigin");
    expect(() => {
      element.apiOrigin = "http://api.tenderai.example";
    }).toThrow("exact HTTPS origin");
  });
});
