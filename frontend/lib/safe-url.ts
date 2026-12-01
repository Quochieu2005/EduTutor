const PLACEHOLDER_ORIGIN = "http://edututor.invalid";

/**
 * Returns `value` only when it is a same-site path ("/classes?x=1"); otherwise `fallback`.
 *
 * `startsWith("/")` is not enough: "//evil.com", "/\\evil.com" and "/<tab>/evil.com"
 * are all parsed by browsers as another host, which turns a `returnTo` parameter
 * into an open redirect (a phishing link on our own domain).
 */
export function safeInternalPath(value: unknown, fallback = "/Home"): string {
  if (typeof value !== "string") return fallback;
  const candidate = value.trim();
  if (!candidate.startsWith("/") || candidate.startsWith("//")) return fallback;
  if (candidate.includes("\\") || /[\u0000-\u001f\u007f]/.test(candidate)) return fallback;
  try {
    const parsed = new URL(candidate, PLACEHOLDER_ORIGIN);
    if (parsed.origin !== PLACEHOLDER_ORIGIN) return fallback;
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return fallback;
  }
}

/** A link coming from the CMS: allow http(s) and same-site paths only. */
export function safeLinkUrl(value?: string | null): string | undefined {
  const candidate = value?.trim();
  if (!candidate) return undefined;
  if (candidate.startsWith("/")) {
    const path = safeInternalPath(candidate, "");
    return path || undefined;
  }
  try {
    const parsed = new URL(candidate);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : undefined;
  } catch {
    return undefined;
  }
}
