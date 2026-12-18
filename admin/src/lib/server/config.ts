/**
 * Server-only settings. Nothing here is prefixed NEXT_PUBLIC_, so none of it is
 * ever inlined into the browser bundle.
 */

const DEFAULT_API_URL = "http://localhost:8000";

/** Base URL of the QRZA API as the admin server reaches it (QRZA_API_URL). */
export function apiBaseUrl(): string {
  const raw = process.env.QRZA_API_URL ?? DEFAULT_API_URL;
  const url = new URL(raw);
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error("QRZA_API_URL must be an http or https URL");
  }
  // Drop any trailing slash so paths join cleanly.
  return url.origin + url.pathname.replace(/\/+$/, "");
}

/** True in production builds: cookies are then Secure and use the __Host- prefix. */
export function isProduction(): boolean {
  return process.env.NODE_ENV === "production";
}

/**
 * Whether to pass the browser's X-Forwarded-For on to the API, so its per-IP
 * rate limits count real clients. Only safe when the admin server is reachable
 * solely through a reverse proxy that sets that header (QRZA_ADMIN_FORWARD_CLIENT_IP=true).
 */
export function forwardClientIp(): boolean {
  return process.env.QRZA_ADMIN_FORWARD_CLIENT_IP === "true";
}
