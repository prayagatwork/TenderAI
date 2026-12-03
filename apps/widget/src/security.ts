const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);
const SENSITIVE_QUERY_KEYS = /^(api[-_]?key|access[-_]?token|token|secret|authorization|auth)$/i;

function browserBaseUrl(): string | undefined {
  if (typeof document === "undefined") return undefined;
  return document.baseURI;
}

export function toSafeUrl(value: unknown, baseUrl = browserBaseUrl()): string | undefined {
  if (typeof value !== "string" || value.trim() === "") return undefined;

  try {
    const url = baseUrl ? new URL(value.trim(), baseUrl) : new URL(value.trim());
    if (url.username || url.password) return undefined;
    if (url.protocol === "https:") return url.href;
    if (url.protocol === "http:" && LOCAL_HOSTS.has(url.hostname)) return url.href;
  } catch {
    return undefined;
  }

  return undefined;
}

export function toExactHttpsOrigin(value: unknown): string | undefined {
  if (typeof value !== "string" || value.trim() === "") return undefined;
  try {
    const url = new URL(value.trim());
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      (url.pathname !== "" && url.pathname !== "/") ||
      url.search ||
      url.hash
    ) {
      return undefined;
    }
    return url.origin;
  } catch {
    return undefined;
  }
}

export function validateMemorySessionToken(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  if (value.length < 16 || value.length > 8192 || !/^[\x21-\x7e]+$/.test(value)) {
    return undefined;
  }
  return value;
}

export function toSafeDataUrl(value: unknown, baseUrl = browserBaseUrl()): string | undefined {
  const safe = toSafeUrl(value, baseUrl);
  if (!safe) return undefined;

  const url = new URL(safe);
  for (const key of url.searchParams.keys()) {
    if (SENSITIVE_QUERY_KEYS.test(key)) return undefined;
  }
  return safe;
}

export function toSafeHexColor(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = value.trim();
  return /^#[\da-f]{3,4}([\da-f]{3,4})?$/i.test(normalized) ? normalized : undefined;
}

export function clampScore(value: unknown): number {
  const parsed = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(parsed)) return 0;
  return Math.min(100, Math.max(0, Math.round(parsed)));
}
