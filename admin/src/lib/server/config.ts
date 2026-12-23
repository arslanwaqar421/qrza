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

/**
 * The admin's public origin as browsers see it (QRZA_ADMIN_ORIGIN), e.g.
 * "https://admin.qrza.pk", or null when unset. Required in production behind a
 * TLS-terminating proxy: there the server sees its own http URL, so the request
 * URL cannot be trusted for the CSRF origin check.
 */
export function adminOrigin(): string | null {
  const raw = process.env.QRZA_ADMIN_ORIGIN;
  if (!raw) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new Error("QRZA_ADMIN_ORIGIN must be an http or https origin");
  }
  if ((url.protocol !== "http:" && url.protocol !== "https:") || url.origin !== raw.replace(/\/$/, "")) {
    throw new Error("QRZA_ADMIN_ORIGIN must be an http or https origin, with no path");
  }
  return url.origin;
}

/** True in production builds: cookies are then Secure and use the __Host- prefix. */
export function isProduction(): boolean {
  return process.env.NODE_ENV === "production";
}

/**
 * Whether to pass the browser's X-Forwarded-For on to the API, so its per-IP
 * rate limits count real clients. Only safe when the admin server is reachable
 * solely through a reverse proxy that sets that header (QRZA_ADMIN_FORWARD_CLIENT_IP=true),
 * and the API lists the admin server in QRZA_TRUSTED_PROXY_IPS.
 */
export function forwardClientIp(): boolean {
  return process.env.QRZA_ADMIN_FORWARD_CLIENT_IP === "true";
}

/**
 * Whether the sign-in page offers "Continue with Google" (QRZA_ADMIN_GOOGLE_SIGN_IN=true).
 * Turn it on only once the API has Google's web client configured, with its
 * redirect URI set to this admin's /api/session/google/callback.
 */
export function googleSignInEnabled(): boolean {
  return process.env.QRZA_ADMIN_GOOGLE_SIGN_IN === "true";
}
