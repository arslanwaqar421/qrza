/** One path segment the API uses: ids, names and keywords, nothing else. */
const SEGMENT = /^[A-Za-z0-9_-]{1,64}$/;
const MAX_SEGMENTS = 12;

/**
 * Paths the proxy will not forward: sign-in, refresh and sign-out go through
 * /api/session, which keeps the tokens in cookies.
 */
const BLOCKED_FIRST_SEGMENTS = new Set(["auth"]);

/**
 * The API path for proxy segments, or null when they are not a plain API path.
 * Next has already decoded each segment, so anything like "..", "%2F" or a
 * slash inside a segment fails the pattern.
 */
export function toApiPath(segments: readonly string[]): string | null {
  if (segments.length === 0 || segments.length > MAX_SEGMENTS) return null;
  if (!segments.every((s) => SEGMENT.test(s))) return null;
  if (BLOCKED_FIRST_SEGMENTS.has(segments[0])) return null;
  return `/${segments.join("/")}`;
}
