/**
 * Content-Security-Policy for the admin's HTML pages.
 *
 * Scripts run only when they carry this request's nonce ('strict-dynamic' then
 * lets those trusted scripts load the app's chunks). There is no
 * 'unsafe-inline' for scripts, so an injected <script> or inline event handler
 * does not run. Development adds 'unsafe-eval', which React needs there to
 * rebuild server error stacks; production never has it.
 *
 * Inline style attributes stay allowed: React renders `style={...}` as
 * attributes, which a nonce cannot cover, and styles cannot run code.
 */

const NONCE_BYTES = 16;

/** A fresh, unguessable nonce for one response (base64 of 128 random bits). */
export function generateNonce(): string {
  const bytes = new Uint8Array(NONCE_BYTES);
  crypto.getRandomValues(bytes);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

/** The policy for a page response that carries `nonce`. */
export function pageContentSecurityPolicy(nonce: string, isDev: boolean): string {
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(nonce)) {
    throw new Error("CSP nonce must be base64");
  }
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

/**
 * The policy for every other response (API JSON, static files): nothing there
 * needs inline script, so none is allowed at all.
 */
export const STATIC_CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");
