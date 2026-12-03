/**
 * Sanitize external URLs so only http:// and https:// links are clickable.
 * Rejects javascript:, data:, vbscript:, file:, and malformed URLs.
 */
export function sanitizeExternalUrl(rawUrl: string | null | undefined): string | null {
  if (!rawUrl || !rawUrl.trim()) {
    return null;
  }
  try {
    const parsed = new URL(rawUrl.trim());
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Format ISO timestamp safely for UI display without throwing on invalid strings.
 */
export function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatSourceLabel(sourceType: string): string {
  switch (sourceType) {
    case "github":
      return "GitHub";
    case "teams":
      return "Teams";
    case "jira":
      return "Jira";
    default:
      return sourceType;
  }
}
