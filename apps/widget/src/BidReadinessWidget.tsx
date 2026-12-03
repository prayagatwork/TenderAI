import {
  useEffect,
  useId,
  useMemo,
  useState,
  type CSSProperties,
  type MouseEvent,
  type ReactNode
} from "react";

import { getIntlLocale, getWidgetMessages } from "./i18n";
import { clampScore, toSafeHexColor, toSafeUrl } from "./security";
import { WIDGET_STYLES } from "./styles";
import type {
  BidReadinessWidgetProps,
  CitationActionDetail,
  PartnerBrand,
  ReadinessDecision,
  ReadinessRequirement,
  RequirementStatus,
  SourceCitation,
  WidgetActionDetail,
  WidgetConfig,
  WidgetMessages,
  WidgetState
} from "./types";

const DEFAULT_BRAND: PartnerBrand = { name: "Bid readiness" };

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className={`tai-chevron${open ? " tai-chevron--open" : ""}`}
      fill="none"
      viewBox="0 0 20 20"
    >
      <path d="m5 7.5 5 5 5-5" stroke="currentColor" strokeLinecap="round" strokeWidth="1.7" />
    </svg>
  );
}

function FileSearchIcon() {
  return (
    <svg aria-hidden="true" fill="none" height="21" viewBox="0 0 24 24" width="21">
      <path d="M14 3H6.8A1.8 1.8 0 0 0 5 4.8v14.4A1.8 1.8 0 0 0 6.8 21h8.4a1.8 1.8 0 0 0 1.8-1.8V8l-3-5Z" stroke="currentColor" strokeWidth="1.6" />
      <path d="M14 3v5h3M10 11.5a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z" stroke="currentColor" strokeLinecap="round" strokeWidth="1.6" />
      <path d="m12.2 16.7 2 2" stroke="currentColor" strokeLinecap="round" strokeWidth="1.6" />
    </svg>
  );
}

function AlertIcon() {
  return (
    <svg aria-hidden="true" fill="none" height="21" viewBox="0 0 24 24" width="21">
      <path d="M12 3 2.8 19a1.3 1.3 0 0 0 1.1 2h16.2a1.3 1.3 0 0 0 1.1-2L12 3Z" stroke="currentColor" strokeLinejoin="round" strokeWidth="1.6" />
      <path d="M12 9v5M12 17.5v.1" stroke="currentColor" strokeLinecap="round" strokeWidth="1.8" />
    </svg>
  );
}

function Brand({ config, messages }: { config: WidgetConfig; messages: WidgetMessages }) {
  const brand = config.brand ?? DEFAULT_BRAND;
  const safeLogoUrl = toSafeUrl(brand.logoUrl);
  const [logoFailed, setLogoFailed] = useState(false);
  const initials = Array.from(brand.name.trim()).slice(0, 2).join("") || "BR";

  useEffect(() => setLogoFailed(false), [safeLogoUrl]);

  return (
    <div className="tai-brand-row">
      <div className="tai-brand">
        <span className="tai-brand-mark" aria-hidden="true">
          {safeLogoUrl && !logoFailed ? (
            <img
              alt=""
              className="tai-brand-logo"
              onError={() => setLogoFailed(true)}
              src={safeLogoUrl}
            />
          ) : (
            initials
          )}
        </span>
        <span className="tai-brand-name">{brand.name}</span>
      </div>
      {config.showPoweredBy !== false && <span className="tai-powered">{messages.poweredBy}</span>}
    </div>
  );
}

function RiskRail({ requirements }: { requirements: ReadinessRequirement[] }) {
  const segments = requirements.length > 0 ? requirements : [{ status: "unknown" as const }];
  return (
    <div className="tai-risk-rail" aria-hidden="true">
      {segments.map((requirement, index) => (
        <span
          className={`tai-risk-segment tai-risk-segment--${requirement.status}`}
          key={`${"id" in requirement ? requirement.id : "empty"}-${index}`}
        />
      ))}
    </div>
  );
}

function decisionLabel(decision: ReadinessDecision, messages: WidgetMessages): string {
  if (decision === "ready") return messages.decisionReady;
  if (decision === "no_go") return messages.decisionNoGo;
  return messages.decisionReview;
}

function statusLabel(status: RequirementStatus, messages: WidgetMessages): string {
  return messages[status];
}

function formatDate(value: string | undefined, locale: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return undefined;
  return new Intl.DateTimeFormat(getIntlLocale(locale), {
    dateStyle: "medium",
    timeStyle: "short"
  }).format(date);
}

interface CitationProps {
  citation: SourceCitation;
  citationIndex: number;
  requirementId: string;
  messages: WidgetMessages;
  onCitationOpen?: BidReadinessWidgetProps["onCitationOpen"];
}

function Citation({
  citation,
  citationIndex,
  requirementId,
  messages,
  onCitationOpen
}: CitationProps) {
  const safeUrl = toSafeUrl(citation.url);
  const detail: CitationActionDetail = {
    requirementId,
    citationIndex,
    citation,
    url: safeUrl
  };

  function handleOpen(event: MouseEvent<HTMLAnchorElement>) {
    if (onCitationOpen?.(detail) === false) event.preventDefault();
  }

  return (
    <div className="tai-citation">
      <div className="tai-citation-meta">
        <span>{citation.label || messages.source}</span>
        {citation.page !== undefined && <span>{messages.page} {citation.page}</span>}
        {citation.clause && <span>{messages.clause} {citation.clause}</span>}
        {safeUrl && (
          <a
            className="tai-citation-link"
            href={safeUrl}
            onClick={handleOpen}
            rel="noopener noreferrer"
            target="_blank"
          >
            {messages.openSource}<span className="tai-sr-only"> — {citation.label}</span>
          </a>
        )}
      </div>
      {citation.excerpt && <p className="tai-citation-excerpt">“{citation.excerpt}”</p>}
    </div>
  );
}

interface RequirementRowProps {
  requirement: ReadinessRequirement;
  messages: WidgetMessages;
  onCitationOpen?: BidReadinessWidgetProps["onCitationOpen"];
}

function RequirementRow({ requirement, messages, onCitationOpen }: RequirementRowProps) {
  const [open, setOpen] = useState(false);
  const reactId = useId().replace(/:/g, "");
  const buttonId = `tai-requirement-${reactId}`;
  const detailId = `tai-detail-${reactId}`;
  const sourceLabel = requirement.citations.length === 1 ? messages.source : `${messages.source} (${requirement.citations.length})`;

  return (
    <li className="tai-requirement">
      <button
        aria-controls={detailId}
        aria-expanded={open}
        className="tai-requirement-button"
        id={buttonId}
        onClick={() => setOpen((value) => !value)}
        type="button"
      >
        <span className={`tai-status-dot tai-status-dot--${requirement.status}`} aria-hidden="true" />
        <span className="tai-requirement-id">{requirement.id}</span>
        <span className="tai-requirement-main">
          <span className="tai-requirement-title">{requirement.title}</span>
          <span className="tai-requirement-state">
            {statusLabel(requirement.status, messages)} · {requirement.severity === "critical" ? messages.critical : messages.secondary}
          </span>
        </span>
        <span className="tai-sr-only">{open ? messages.hideDetails : messages.showDetails}</span>
        <ChevronIcon open={open} />
      </button>
      {open && (
        <div
          aria-labelledby={buttonId}
          className="tai-requirement-detail"
          id={detailId}
          role="region"
        >
          <div className="tai-detail-grid">
            <div className="tai-detail-block">
              <span className="tai-detail-label">{messages.evidence}</span>
              <p className="tai-detail-value">{requirement.evidence || messages.missing}</p>
            </div>
            <div className="tai-detail-block">
              <span className="tai-detail-label">{messages.requiredAction}</span>
              <p className="tai-detail-value">{requirement.action || messages.humanReview}</p>
            </div>
            <div className="tai-detail-block tai-detail-block--wide">
              <span className="tai-detail-label">{sourceLabel}</span>
              {requirement.citations.length > 0 ? (
                <div className="tai-citations">
                  {requirement.citations.map((citation, index) => (
                    <Citation
                      citation={citation}
                      citationIndex={index}
                      key={`${requirement.id}-citation-${index}`}
                      messages={messages}
                      onCitationOpen={onCitationOpen}
                      requirementId={requirement.id}
                    />
                  ))}
                </div>
              ) : (
                <p className="tai-detail-value">{messages.noSource}</p>
              )}
            </div>
          </div>
        </div>
      )}
    </li>
  );
}

interface StateFrameProps {
  config: WidgetConfig;
  messages: WidgetMessages;
  state: Exclude<WidgetState, "result">;
  title: string;
  copy: string;
  icon: ReactNode;
  onRetry?: () => void;
  retryable?: boolean;
}

function StateFrame({
  config,
  messages,
  state,
  title,
  copy,
  icon,
  onRetry,
  retryable
}: StateFrameProps) {
  return (
    <article className="tai-shell tai-state-shell" aria-busy={state === "loading"}>
      <RiskRail requirements={[]} />
      <div className="tai-header">
        <Brand config={config} messages={messages} />
      </div>
      <div className="tai-state-body" role={state === "error" ? "alert" : "status"}>
        <div className="tai-state-icon">{icon}</div>
        <h2 className="tai-state-title">{title}</h2>
        <p className="tai-state-copy">{copy}</p>
        {state === "loading" && (
          <div className="tai-skeleton-ledger" aria-hidden="true">
            <span className="tai-skeleton-line" />
            <span className="tai-skeleton-line" />
            <span className="tai-skeleton-line" />
          </div>
        )}
        {retryable && onRetry && (
          <button className="tai-retry-button" onClick={onRetry} type="button">
            {messages.retry}
          </button>
        )}
      </div>
    </article>
  );
}

export function BidReadinessWidget({
  data,
  state,
  error,
  config = {},
  onPrimaryAction,
  onCitationOpen,
  onRetry,
  className
}: BidReadinessWidgetProps) {
  const locale = config.locale || "en";
  const ledgerHeadingId = `tai-ledger-${useId().replace(/:/g, "")}`;
  const messages = useMemo(
    () => getWidgetMessages(locale, config.messages),
    [locale, config.messages]
  );
  const resolvedState: WidgetState = state ?? (error ? "error" : data ? "result" : "empty");
  const accent = toSafeHexColor(config.theme?.accentColor);
  const rootStyle = {
    ...config.theme?.style,
    ...(accent ? { "--tai-accent": accent } : {})
  } as CSSProperties;
  const rootClass = `tai-widget${className ? ` ${className}` : ""}`;

  let content: ReactNode;
  if (resolvedState === "loading") {
    content = (
      <StateFrame
        config={config}
        copy={messages.loadingBody}
        icon={<div className="tai-loader" />}
        messages={messages}
        state="loading"
        title={messages.analysisInProgress}
      />
    );
  } else if (resolvedState === "error") {
    content = (
      <StateFrame
        config={config}
        copy={error?.message || messages.errorBody}
        icon={<AlertIcon />}
        messages={messages}
        onRetry={onRetry}
        retryable={error?.retryable !== false}
        state="error"
        title={error?.title || messages.errorTitle}
      />
    );
  } else if (resolvedState === "empty" || !data) {
    content = (
      <StateFrame
        config={config}
        copy={messages.emptyBody}
        icon={<FileSearchIcon />}
        messages={messages}
        state="empty"
        title={messages.emptyTitle}
      />
    );
  } else {
    const score = clampScore(data.score);
    const updated = formatDate(data.updatedAt, locale);
    const confidence =
      data.automationConfidence === undefined
        ? "—"
        : `${clampScore(data.automationConfidence)}%`;
    const actionDetail: WidgetActionDetail = {
      actionId: data.primaryAction?.id || "primary",
      tenderReference: data.tender.reference,
      requestId: data.requestId,
      fingerprint: data.fingerprint,
      url: toSafeUrl(data.primaryAction?.url)
    };
    const actionLabel =
      config.primaryActionLabel || data.primaryAction?.label || messages.primaryDefault;

    content = (
      <article className="tai-shell">
        <RiskRail requirements={data.requirements} />
        <header className="tai-header">
          <Brand config={config} messages={messages} />
          <div className="tai-heading-row">
            <div className="tai-heading-copy">
              <p className="tai-kicker">
                {messages.tenderReference} / {data.tender.reference}
                {data.tender.buyer ? ` · ${data.tender.buyer}` : ""}
              </p>
              <h2 className="tai-title">{data.tender.title}</h2>
              <p className="tai-summary">{data.summary}</p>
            </div>
            <div>
              <div className="tai-score" aria-hidden="true">
                <span className="tai-score-number">{score}</span>
                <span className="tai-score-denominator">/100</span>
              </div>
              <meter aria-label={messages.scoreLabel} className="tai-sr-only" max="100" min="0" value={score}>
                {score} / 100
              </meter>
              <span className="tai-score-caption">{messages.scoreLabel}</span>
            </div>
          </div>
          <div className="tai-meta-row">
            <span className={`tai-decision tai-decision--${data.decision}`}>
              {decisionLabel(data.decision, messages)}
            </span>
            <span className="tai-stat">
              <span className="tai-stat-value">{data.requirements.length}</span>
              <span className="tai-stat-label">{messages.requirements}</span>
            </span>
            <span className="tai-stat">
              <span className="tai-stat-value">{confidence}</span>
              <span className="tai-stat-label">{messages.automationConfidence}</span>
            </span>
          </div>
        </header>

        <section className="tai-ledger" aria-labelledby={ledgerHeadingId}>
          <div className="tai-ledger-title-row">
            <h3 className="tai-ledger-title" id={ledgerHeadingId}>{messages.evidenceLedger}</h3>
            {updated && <span className="tai-ledger-count">{messages.updated} {updated}</span>}
          </div>
          {data.requirements.length > 0 ? (
            <ul className="tai-requirements">
              {data.requirements.map((requirement) => (
                <RequirementRow
                  key={requirement.id}
                  messages={messages}
                  onCitationOpen={onCitationOpen}
                  requirement={requirement}
                />
              ))}
            </ul>
          ) : (
            <p className="tai-ledger-empty">{messages.noSource}</p>
          )}
        </section>

        <footer className="tai-footer">
          <p className="tai-review-note">{messages.humanReview}</p>
          <button
            className="tai-primary-button"
            onClick={() => onPrimaryAction?.(actionDetail)}
            type="button"
          >
            {actionLabel}
          </button>
        </footer>
      </article>
    );
  }

  return (
    <div
      aria-label={messages.regionLabel}
      className={rootClass}
      lang={locale}
      role="region"
      style={rootStyle}
    >
      <style nonce={config.theme?.styleNonce}>{WIDGET_STYLES}</style>
      {content}
    </div>
  );
}
