export const WIDGET_STYLES = String.raw`
  :host {
    color-scheme: light;
    display: block;
    min-width: 0;
  }

  .tai-widget,
  .tai-widget * {
    box-sizing: border-box;
  }

  .tai-widget {
    --_tai-accent: var(--tai-accent, #4f46e5);
    --_tai-accent-soft: var(--tai-accent-soft, #eef0ff);
    --_tai-saffron: var(--tai-saffron, #c76a09);
    --_tai-danger: var(--tai-danger, #b83a3f);
    --_tai-success: var(--tai-success, #14785a);
    --_tai-ink: var(--tai-ink, #172033);
    --_tai-muted: var(--tai-muted, #64718a);
    --_tai-line: var(--tai-line, #dbe1eb);
    --_tai-canvas: var(--tai-canvas, #f3f5f9);
    --_tai-surface: var(--tai-surface, #ffffff);
    --_tai-radius: var(--tai-radius, 14px);
    --_tai-font: var(--tai-font, "IBM Plex Sans", "Aptos", "Segoe UI", sans-serif);
    --_tai-mono: var(--tai-mono, "IBM Plex Mono", "SFMono-Regular", Consolas, monospace);
    color: var(--_tai-ink);
    font-family: var(--_tai-font);
    font-size: 14px;
    line-height: 1.45;
    width: 100%;
  }

  .tai-shell {
    background: var(--_tai-surface);
    border: 1px solid var(--_tai-line);
    border-radius: var(--_tai-radius);
    box-shadow: 0 14px 40px rgba(23, 32, 51, 0.1), 0 2px 6px rgba(23, 32, 51, 0.04);
    margin: 0;
    max-width: 720px;
    overflow: hidden;
    position: relative;
  }

  .tai-risk-rail {
    background: var(--_tai-line);
    bottom: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
    left: 0;
    padding: 1px 0;
    position: absolute;
    top: 0;
    width: 5px;
    z-index: 2;
  }

  .tai-risk-segment {
    background: var(--_tai-muted);
    flex: 1 1 0;
    min-height: 2px;
  }

  .tai-risk-segment--matched { background: var(--_tai-success); }
  .tai-risk-segment--weak { background: var(--_tai-saffron); }
  .tai-risk-segment--missing { background: var(--_tai-danger); }
  .tai-risk-segment--unknown { background: var(--_tai-muted); }

  .tai-header {
    background:
      linear-gradient(120deg, color-mix(in srgb, var(--_tai-accent) 7%, transparent), transparent 58%),
      var(--_tai-surface);
    border-bottom: 1px solid var(--_tai-line);
    padding: 20px 20px 18px 24px;
  }

  .tai-brand-row,
  .tai-heading-row,
  .tai-meta-row,
  .tai-footer,
  .tai-ledger-title-row,
  .tai-citation-meta {
    align-items: center;
    display: flex;
  }

  .tai-brand-row {
    justify-content: space-between;
    margin-bottom: 16px;
    min-height: 28px;
  }

  .tai-brand {
    align-items: center;
    display: flex;
    gap: 9px;
    min-width: 0;
  }

  .tai-brand-mark {
    align-items: center;
    background: var(--_tai-accent);
    border-radius: 7px;
    color: white;
    display: inline-flex;
    flex: 0 0 28px;
    font-family: var(--_tai-mono);
    font-size: 11px;
    font-weight: 750;
    height: 28px;
    justify-content: center;
    letter-spacing: -0.03em;
    overflow: hidden;
    text-transform: uppercase;
    width: 28px;
  }

  .tai-brand-logo {
    height: 100%;
    object-fit: contain;
    width: 100%;
  }

  .tai-brand-name {
    font-size: 13px;
    font-weight: 720;
    max-width: 260px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .tai-powered {
    color: var(--_tai-muted);
    font-size: 11px;
    margin-left: 8px;
    text-align: right;
  }

  .tai-heading-row {
    align-items: flex-start;
    gap: 18px;
    justify-content: space-between;
  }

  .tai-heading-copy {
    min-width: 0;
  }

  .tai-kicker {
    color: var(--_tai-muted);
    font-family: var(--_tai-mono);
    font-size: 10px;
    font-weight: 680;
    letter-spacing: 0.08em;
    margin: 0 0 5px;
    overflow-wrap: anywhere;
    text-transform: uppercase;
  }

  .tai-title {
    color: var(--_tai-ink);
    font-size: clamp(18px, 4vw, 23px);
    font-weight: 730;
    letter-spacing: -0.035em;
    line-height: 1.16;
    margin: 0;
  }

  .tai-summary {
    color: #46536b;
    font-size: 13px;
    margin: 10px 0 0;
    max-width: 62ch;
  }

  .tai-score {
    align-items: baseline;
    display: flex;
    flex: 0 0 auto;
    gap: 2px;
    position: relative;
  }

  .tai-score-number {
    color: var(--_tai-ink);
    font-family: var(--_tai-mono);
    font-size: 38px;
    font-variant-numeric: tabular-nums;
    font-weight: 720;
    letter-spacing: -0.08em;
    line-height: 1;
  }

  .tai-score-denominator {
    color: var(--_tai-muted);
    font-family: var(--_tai-mono);
    font-size: 11px;
  }

  .tai-score-caption {
    color: var(--_tai-muted);
    display: block;
    font-size: 10px;
    margin-top: 4px;
    text-align: right;
  }

  .tai-meta-row {
    align-items: stretch;
    border-top: 1px solid var(--_tai-line);
    gap: 0;
    margin-top: 17px;
    padding-top: 14px;
  }

  .tai-decision {
    align-items: center;
    border-radius: 999px;
    display: inline-flex;
    font-size: 11px;
    font-weight: 720;
    gap: 6px;
    line-height: 1;
    margin-right: auto;
    padding: 7px 10px;
  }

  .tai-decision::before {
    background: currentColor;
    border-radius: 50%;
    content: "";
    height: 6px;
    width: 6px;
  }

  .tai-decision--ready { background: #e6f5ef; color: var(--_tai-success); }
  .tai-decision--review { background: #fff3df; color: #9b5408; }
  .tai-decision--no_go { background: #fdebed; color: var(--_tai-danger); }

  .tai-stat {
    border-left: 1px solid var(--_tai-line);
    margin-left: 13px;
    padding-left: 13px;
  }

  .tai-stat-value {
    color: var(--_tai-ink);
    display: block;
    font-family: var(--_tai-mono);
    font-size: 12px;
    font-variant-numeric: tabular-nums;
    font-weight: 700;
    text-align: right;
  }

  .tai-stat-label {
    color: var(--_tai-muted);
    display: block;
    font-size: 10px;
    margin-top: 1px;
    white-space: nowrap;
  }

  .tai-ledger {
    padding: 18px 20px 8px 24px;
  }

  .tai-ledger-title-row {
    justify-content: space-between;
    margin: 0 0 10px;
  }

  .tai-ledger-title {
    font-size: 12px;
    font-weight: 760;
    letter-spacing: 0.055em;
    margin: 0;
    text-transform: uppercase;
  }

  .tai-ledger-count {
    color: var(--_tai-muted);
    font-family: var(--_tai-mono);
    font-size: 10px;
  }

  .tai-requirements {
    border-bottom: 1px solid var(--_tai-line);
    list-style: none;
    margin: 0;
    padding: 0;
  }

  .tai-requirement {
    border-top: 1px solid var(--_tai-line);
  }

  .tai-requirement-button {
    align-items: center;
    appearance: none;
    background: transparent;
    border: 0;
    color: inherit;
    cursor: pointer;
    display: grid;
    font: inherit;
    gap: 9px;
    grid-template-columns: 9px minmax(64px, auto) 1fr auto;
    min-height: 52px;
    padding: 9px 2px;
    text-align: left;
    width: 100%;
  }

  .tai-requirement-button:hover {
    background: color-mix(in srgb, var(--_tai-accent) 4%, transparent);
  }

  .tai-requirement-button:focus-visible,
  .tai-primary-button:focus-visible,
  .tai-retry-button:focus-visible,
  .tai-citation-link:focus-visible {
    border-radius: 7px;
    outline: 3px solid color-mix(in srgb, var(--_tai-accent) 28%, transparent);
    outline-offset: 2px;
  }

  .tai-status-dot {
    background: var(--_tai-muted);
    border-radius: 2px;
    height: 9px;
    width: 9px;
  }

  .tai-status-dot--matched { background: var(--_tai-success); }
  .tai-status-dot--weak { background: var(--_tai-saffron); }
  .tai-status-dot--missing { background: var(--_tai-danger); }

  .tai-requirement-id {
    color: var(--_tai-muted);
    font-family: var(--_tai-mono);
    font-size: 9px;
    font-weight: 650;
    letter-spacing: 0.04em;
    overflow-wrap: anywhere;
    text-transform: uppercase;
  }

  .tai-requirement-main {
    min-width: 0;
  }

  .tai-requirement-title {
    color: var(--_tai-ink);
    display: block;
    font-size: 12px;
    font-weight: 650;
    line-height: 1.35;
  }

  .tai-requirement-state {
    color: var(--_tai-muted);
    display: block;
    font-size: 10px;
    margin-top: 2px;
  }

  .tai-chevron {
    color: var(--_tai-muted);
    height: 16px;
    transform: rotate(0deg);
    transition: transform 160ms ease;
    width: 16px;
  }

  .tai-chevron--open { transform: rotate(180deg); }

  .tai-requirement-detail {
    animation: tai-detail-in 160ms ease-out;
    background: var(--_tai-canvas);
    border-left: 2px solid var(--_tai-line);
    margin: 0 2px 12px 20px;
    padding: 12px 14px;
  }

  .tai-detail-grid {
    display: grid;
    gap: 12px;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .tai-detail-block--wide { grid-column: 1 / -1; }

  .tai-detail-label {
    color: var(--_tai-muted);
    display: block;
    font-family: var(--_tai-mono);
    font-size: 9px;
    font-weight: 650;
    letter-spacing: 0.07em;
    margin-bottom: 4px;
    text-transform: uppercase;
  }

  .tai-detail-value {
    color: #3f4c63;
    font-size: 11px;
    margin: 0;
  }

  .tai-citations {
    display: grid;
    gap: 7px;
  }

  .tai-citation {
    background: var(--_tai-surface);
    border: 1px solid var(--_tai-line);
    border-radius: 8px;
    padding: 9px 10px;
  }

  .tai-citation-meta {
    color: var(--_tai-muted);
    flex-wrap: wrap;
    font-family: var(--_tai-mono);
    font-size: 9px;
    gap: 5px 9px;
  }

  .tai-citation-excerpt {
    color: #354158;
    font-size: 11px;
    line-height: 1.48;
    margin: 6px 0 0;
  }

  .tai-citation-link {
    color: var(--_tai-accent);
    font-family: var(--_tai-font);
    font-size: 10px;
    font-weight: 700;
    margin-left: auto;
    text-decoration: none;
  }

  .tai-citation-link:hover { text-decoration: underline; }

  .tai-ledger-empty {
    border: 1px dashed var(--_tai-line);
    border-radius: 9px;
    color: var(--_tai-muted);
    font-size: 11px;
    margin: 0;
    padding: 16px;
    text-align: center;
  }

  .tai-footer {
    gap: 14px;
    justify-content: space-between;
    padding: 14px 20px 18px 24px;
  }

  .tai-review-note {
    color: var(--_tai-muted);
    font-size: 10px;
    margin: 0;
    max-width: 250px;
  }

  .tai-primary-button,
  .tai-retry-button {
    align-items: center;
    appearance: none;
    border-radius: 9px;
    cursor: pointer;
    display: inline-flex;
    font-family: var(--_tai-font);
    font-size: 12px;
    font-weight: 720;
    justify-content: center;
    min-height: 42px;
    padding: 0 16px;
  }

  .tai-primary-button {
    background: var(--_tai-accent);
    border: 1px solid var(--_tai-accent);
    box-shadow: 0 4px 12px color-mix(in srgb, var(--_tai-accent) 22%, transparent);
    color: white;
    min-width: 178px;
  }

  .tai-primary-button:hover { filter: brightness(0.94); }
  .tai-primary-button:active { transform: translateY(1px); }

  .tai-state-shell {
    min-height: 296px;
  }

  .tai-state-body {
    align-items: center;
    display: flex;
    flex-direction: column;
    justify-content: center;
    min-height: 244px;
    padding: 42px 28px;
    text-align: center;
  }

  .tai-state-icon {
    align-items: center;
    background: var(--_tai-accent-soft);
    border: 1px solid color-mix(in srgb, var(--_tai-accent) 16%, transparent);
    border-radius: 12px;
    color: var(--_tai-accent);
    display: flex;
    height: 42px;
    justify-content: center;
    margin-bottom: 14px;
    width: 42px;
  }

  .tai-state-title {
    font-size: 16px;
    font-weight: 730;
    letter-spacing: -0.02em;
    margin: 0;
  }

  .tai-state-copy {
    color: var(--_tai-muted);
    font-size: 12px;
    margin: 7px 0 0;
    max-width: 390px;
  }

  .tai-retry-button {
    background: var(--_tai-surface);
    border: 1px solid var(--_tai-line);
    color: var(--_tai-ink);
    margin-top: 18px;
  }

  .tai-loader {
    animation: tai-spin 1s linear infinite;
    border: 2px solid color-mix(in srgb, var(--_tai-accent) 24%, transparent);
    border-radius: 50%;
    border-top-color: var(--_tai-accent);
    height: 20px;
    width: 20px;
  }

  .tai-skeleton-ledger {
    display: grid;
    gap: 10px;
    margin-top: 23px;
    max-width: 360px;
    width: 100%;
  }

  .tai-skeleton-line {
    animation: tai-pulse 1.4s ease-in-out infinite;
    background: linear-gradient(90deg, var(--_tai-line), #eef1f6, var(--_tai-line));
    background-size: 220% 100%;
    border-radius: 4px;
    height: 7px;
  }

  .tai-skeleton-line:nth-child(2) { animation-delay: 100ms; width: 86%; }
  .tai-skeleton-line:nth-child(3) { animation-delay: 200ms; width: 68%; }

  .tai-sr-only {
    clip: rect(0, 0, 0, 0);
    clip-path: inset(50%);
    height: 1px;
    overflow: hidden;
    position: absolute;
    white-space: nowrap;
    width: 1px;
  }

  @keyframes tai-spin { to { transform: rotate(360deg); } }
  @keyframes tai-pulse { 0%, 100% { background-position: 0 0; } 50% { background-position: 100% 0; } }
  @keyframes tai-detail-in { from { opacity: 0; transform: translateY(-3px); } to { opacity: 1; transform: none; } }

  @media (max-width: 520px) {
    .tai-header { padding: 17px 15px 15px 20px; }
    .tai-powered { display: none; }
    .tai-heading-row { gap: 12px; }
    .tai-score-number { font-size: 31px; }
    .tai-score-caption { display: none; }
    .tai-meta-row { flex-wrap: wrap; row-gap: 10px; }
    .tai-stat { margin-left: 10px; padding-left: 10px; }
    .tai-ledger { padding: 16px 14px 6px 20px; }
    .tai-requirement-button { grid-template-columns: 9px 1fr auto; }
    .tai-requirement-id { display: none; }
    .tai-requirement-detail { margin-left: 11px; }
    .tai-detail-grid { grid-template-columns: 1fr; }
    .tai-detail-block--wide { grid-column: auto; }
    .tai-footer { align-items: stretch; flex-direction: column; padding: 12px 14px 16px 20px; }
    .tai-review-note { max-width: none; }
    .tai-primary-button { width: 100%; }
  }

  @media (prefers-reduced-motion: reduce) {
    .tai-widget *,
    .tai-widget *::before,
    .tai-widget *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      scroll-behavior: auto !important;
      transition-duration: 0.01ms !important;
    }
  }

  @media (forced-colors: active) {
    .tai-status-dot,
    .tai-decision::before,
    .tai-risk-segment { forced-color-adjust: none; }
    .tai-primary-button { border: 2px solid ButtonText; }
  }
`;
