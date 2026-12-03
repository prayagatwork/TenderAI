const HTTP_PROTOCOLS = new Set(["http:", "https:"]);

export function safeExternalUrl(value?: string, fallback?: string): string {
  const candidates = [value, fallback].filter(Boolean) as string[];

  for (const candidate of candidates) {
    try {
      const url = new URL(candidate, window.location.origin);
      if (HTTP_PROTOCOLS.has(url.protocol)) {
        return url.toString();
      }
    } catch {
      continue;
    }
  }

  return "";
}

export function openExternalUrl(value?: string, fallback?: string): boolean {
  const url = safeExternalUrl(value, fallback);
  if (!url) return false;

  window.open(url, "_blank", "noopener,noreferrer");
  return true;
}
