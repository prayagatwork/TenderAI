import { createRoot, type Root } from "react-dom/client";

import { adaptPartnerReadiness, unwrapReadinessPayload } from "./adapter";
import { BidReadinessWidget } from "./BidReadinessWidget";
import {
  toExactHttpsOrigin,
  toSafeDataUrl,
  validateMemorySessionToken
} from "./security";
import type {
  CitationActionDetail,
  PartnerReadinessInput,
  ReadinessResult,
  WidgetActionDetail,
  WidgetConfig,
  WidgetError,
  WidgetState
} from "./types";

export const TENDER_AI_WIDGET_TAG = "tender-ai-readiness";
export const TENDER_AI_EVENTS = {
  primaryAction: "tenderai:primary-action",
  citationOpen: "tenderai:citation-open",
  retry: "tenderai:retry",
  ready: "tenderai:ready",
  error: "tenderai:error"
} as const;

const MAX_RESPONSE_BYTES = 1_500_000;
const STATES = new Set<WidgetState>(["loading", "error", "empty", "result"]);

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function optionalString(value: unknown): boolean {
  return value === undefined || typeof value === "string";
}

function isCitation(value: unknown): boolean {
  if (!isRecord(value)) return false;
  return (
    optionalString(value.label) &&
    (value.page === undefined || typeof value.page === "string" || typeof value.page === "number") &&
    optionalString(value.clause) &&
    optionalString(value.url) &&
    optionalString(value.excerpt)
  );
}

function isDirectResult(value: unknown): value is ReadinessResult {
  if (!isRecord(value) || !isRecord(value.tender) || !Array.isArray(value.requirements)) return false;
  return (
    typeof value.tender.reference === "string" &&
    typeof value.tender.title === "string" &&
    typeof value.summary === "string" &&
    typeof value.score === "number" &&
    ["ready", "review", "no_go"].includes(String(value.decision)) &&
    optionalString(value.tender.buyer) &&
    optionalString(value.tender.dueAt) &&
    (value.automationConfidence === undefined || typeof value.automationConfidence === "number") &&
    optionalString(value.updatedAt) &&
    optionalString(value.requestId) &&
    optionalString(value.fingerprint) &&
    value.requirements.every(
      (item) =>
        isRecord(item) &&
        typeof item.id === "string" &&
        typeof item.title === "string" &&
        ["matched", "weak", "missing", "unknown"].includes(String(item.status)) &&
        ["critical", "secondary"].includes(String(item.severity)) &&
        optionalString(item.evidence) &&
        optionalString(item.action) &&
        (item.confidence === undefined || typeof item.confidence === "number") &&
        Array.isArray(item.citations) &&
        item.citations.every(isCitation)
    )
  );
}

function attributeState(value: string | null): WidgetState | undefined {
  return value && STATES.has(value as WidgetState) ? (value as WidgetState) : undefined;
}

export class TenderAIReadinessElement extends HTMLElement {
  static get observedAttributes(): string[] {
    return [
      "accent-color",
      "buyer-name",
      "data-url",
      "locale",
      "partner-logo-url",
      "partner-name",
      "primary-action-label",
      "show-powered-by",
      "state",
      "tender-reference",
      "tender-title"
    ];
  }

  private readonly mountNode: HTMLDivElement;
  private reactRoot?: Root;
  private abortController?: AbortController;
  private _config: WidgetConfig = {};
  private _data: ReadinessResult | null = null;
  private _error: WidgetError | null = null;
  private _state: WidgetState = "empty";
  #apiOrigin?: string;
  #sessionToken?: string;

  constructor() {
    super();
    const shadow = this.attachShadow({ mode: "open" });
    this.mountNode = document.createElement("div");
    this.mountNode.setAttribute("part", "mount");
    shadow.append(this.mountNode);
  }

  get config(): WidgetConfig {
    return this._config;
  }

  set config(value: WidgetConfig) {
    this._config = value && typeof value === "object" ? value : {};
    this.renderWidget();
  }

  get apiOrigin(): string | undefined {
    return this.#apiOrigin;
  }

  set apiOrigin(value: string | null | undefined) {
    const nextOrigin = value == null ? undefined : toExactHttpsOrigin(value);
    if (value != null && !nextOrigin) {
      throw new TypeError("Widget API origin must be an exact HTTPS origin.");
    }
    if (nextOrigin !== this.#apiOrigin) {
      this.abortController?.abort();
      this.#sessionToken = undefined;
      this.#apiOrigin = nextOrigin;
    }
  }

  set sessionToken(value: string | null | undefined) {
    if (value == null) {
      this.clearWidgetSession();
      return;
    }
    if (!this.#apiOrigin) {
      throw new TypeError("Configure apiOrigin before assigning a widget session token.");
    }
    const token = validateMemorySessionToken(value);
    if (!token) throw new TypeError("Widget session token is invalid.");
    this.abortController?.abort();
    this.#sessionToken = token;
    if (this.isConnected && this.hasAttribute("data-url")) void this.refresh();
  }

  setSessionToken(value: string): void {
    this.sessionToken = value;
  }

  clearWidgetSession(): void {
    this.abortController?.abort();
    this.#sessionToken = undefined;
  }

  get data(): ReadinessResult | null {
    return this._data;
  }

  set data(value: ReadinessResult | null) {
    this.abortController?.abort();
    this._data = value;
    this._error = null;
    this._state = value ? "result" : "empty";
    this.renderWidget();
  }

  get error(): WidgetError | null {
    return this._error;
  }

  set error(value: WidgetError | null) {
    this._error = value;
    this._state = value ? "error" : this._data ? "result" : "empty";
    this.renderWidget();
  }

  get state(): WidgetState {
    return this._state;
  }

  set state(value: WidgetState) {
    if (!STATES.has(value)) return;
    this._state = value;
    this.renderWidget();
  }

  connectedCallback(): void {
    this.reactRoot ??= createRoot(this.mountNode);
    this._state = attributeState(this.getAttribute("state")) ?? this._state;
    this.renderWidget();
    if (this.hasAttribute("data-url") && (!this.#apiOrigin || this.#sessionToken)) {
      void this.refresh();
    }
  }

  disconnectedCallback(): void {
    this.abortController?.abort();
    this.abortController = undefined;
    this.#sessionToken = undefined;
    this.reactRoot?.unmount();
    this.reactRoot = undefined;
  }

  attributeChangedCallback(name: string, oldValue: string | null, newValue: string | null): void {
    if (oldValue === newValue) return;
    if (name === "state") this._state = attributeState(newValue) ?? (this._data ? "result" : "empty");
    if (name === "data-url" && this.isConnected) {
      void this.refresh();
      return;
    }
    this.renderWidget();
  }

  async refresh(): Promise<void> {
    const rawUrl = this.getAttribute("data-url");
    const dataUrl = toSafeDataUrl(rawUrl);
    if (!dataUrl) {
      this.failLoad("unsafe_data_url");
      return;
    }

    const requestOrigin = new URL(dataUrl).origin;
    const sessionOrigin = this.#apiOrigin;
    const sessionToken = this.#sessionToken;
    if (sessionOrigin && !sessionToken) {
      this.failLoad("session_token_required");
      return;
    }
    if (sessionToken && (!sessionOrigin || requestOrigin !== sessionOrigin)) {
      this.failLoad("unsafe_session_origin");
      return;
    }

    this.abortController?.abort();
    const controller = new AbortController();
    this.abortController = controller;
    this._state = "loading";
    this._error = null;
    this.renderWidget();

    try {
      const headers: Record<string, string> = { Accept: "application/json" };
      if (sessionToken) headers.Authorization = `Bearer ${sessionToken}`;
      const response = await fetch(dataUrl, {
        cache: "no-store",
        credentials: "omit",
        headers,
        method: "GET",
        redirect: "error",
        referrerPolicy: "strict-origin-when-cross-origin",
        signal: controller.signal
      });
      if (response.redirected || response.type === "opaqueredirect") {
        throw new Error("Redirected report responses are not allowed.");
      }
      if (response.url && new URL(response.url).origin !== requestOrigin) {
        throw new Error("Report response origin did not match the request origin.");
      }
      if (sessionToken && (!response.url || new URL(response.url).origin !== sessionOrigin)) {
        throw new Error("Authenticated report response origin could not be verified.");
      }
      if (!response.ok) throw new Error(`Report request returned ${response.status}.`);

      const contentType = response.headers.get("content-type")?.toLowerCase() || "";
      if (!contentType.includes("json")) throw new Error("Report response was not JSON.");

      const declaredLength = Number(response.headers.get("content-length"));
      if (Number.isFinite(declaredLength) && declaredLength > MAX_RESPONSE_BYTES) {
        throw new Error("Report response exceeded the size limit.");
      }
      const text = await response.text();
      if (new TextEncoder().encode(text).byteLength > MAX_RESPONSE_BYTES) {
        throw new Error("Report response exceeded the size limit.");
      }
      const rawPayload: unknown = JSON.parse(text);
      const payload = unwrapReadinessPayload(rawPayload);
      const isPartnerPayload =
        isRecord(payload) &&
        ("requirement_matrix" in payload || "eligibility_status" in payload || "widget_payload" in payload);
      if (!isDirectResult(payload) && !isPartnerPayload) {
        throw new Error("Report response did not match a supported readiness schema.");
      }
      const result = isDirectResult(payload)
        ? payload
        : adaptPartnerReadiness(rawPayload as PartnerReadinessInput, {
            sourceBaseUrl: dataUrl,
            tender: {
              buyer: this.getAttribute("buyer-name") || undefined,
              reference: this.getAttribute("tender-reference") || undefined,
              title: this.getAttribute("tender-title") || undefined
            }
          });

      if (controller.signal.aborted) return;
      this._data = result;
      this._error = null;
      this._state = "result";
      this.renderWidget();
      this.emit(TENDER_AI_EVENTS.ready, {
        requestId: result.requestId,
        fingerprint: result.fingerprint,
        tenderReference: result.tender.reference
      }, false);
    } catch (error) {
      if (controller.signal.aborted) return;
      this.failLoad("report_load_failed");
    }
  }

  private failLoad(code: string): void {
    this._state = "error";
    this._error = { code, retryable: true };
    this.renderWidget();
    this.emit(TENDER_AI_EVENTS.error, { code }, false);
  }

  private attributeConfig(): WidgetConfig {
    const showPoweredBy = this.getAttribute("show-powered-by");
    return {
      ...this._config,
      locale: this.getAttribute("locale") || this._config.locale,
      brand: {
        ...this._config.brand,
        name:
          this.getAttribute("partner-name") ||
          this._config.brand?.name ||
          "Bid readiness",
        logoUrl:
          this.getAttribute("partner-logo-url") ||
          this._config.brand?.logoUrl
      },
      primaryActionLabel:
        this.getAttribute("primary-action-label") ||
        this._config.primaryActionLabel,
      showPoweredBy:
        showPoweredBy === null
          ? this._config.showPoweredBy
          : !["false", "0", "off"].includes(showPoweredBy.toLowerCase()),
      theme: {
        ...this._config.theme,
        accentColor:
          this.getAttribute("accent-color") ||
          this._config.theme?.accentColor
      }
    };
  }

  private emit<T>(name: string, detail: T, cancelable = true): boolean {
    return this.dispatchEvent(
      new CustomEvent<T>(name, {
        bubbles: true,
        cancelable,
        composed: true,
        detail
      })
    );
  }

  private handlePrimaryAction = (detail: WidgetActionDetail): boolean =>
    this.emit(TENDER_AI_EVENTS.primaryAction, detail);

  private handleCitationOpen = (detail: CitationActionDetail): boolean =>
    this.emit(TENDER_AI_EVENTS.citationOpen, detail);

  private handleRetry = (): void => {
    const continueDefault = this.emit(TENDER_AI_EVENTS.retry, { code: this._error?.code });
    if (continueDefault && this.hasAttribute("data-url")) void this.refresh();
  };

  private renderWidget(): void {
    if (!this.reactRoot) return;
    this.reactRoot.render(
      <BidReadinessWidget
        config={this.attributeConfig()}
        data={this._data}
        error={this._error}
        onCitationOpen={this.handleCitationOpen}
        onPrimaryAction={this.handlePrimaryAction}
        onRetry={this.handleRetry}
        state={this._state}
      />
    );
  }
}

export function defineTenderAIWidget(tagName = TENDER_AI_WIDGET_TAG): void {
  if (typeof customElements === "undefined") return;
  if (!/^[a-z][.\d_a-z-]*-[.\d_a-z-]+$/.test(tagName)) {
    throw new Error("Custom element names must be lowercase and contain a hyphen.");
  }
  if (!customElements.get(tagName)) customElements.define(tagName, TenderAIReadinessElement);
}

declare global {
  interface HTMLElementTagNameMap {
    "tender-ai-readiness": TenderAIReadinessElement;
  }
}
