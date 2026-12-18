import type { NextRequest } from "next/server";

import { adminOrigin } from "./config";

/** The header every state-changing call from the admin UI sends. */
export const CSRF_HEADER = "x-qrza-csrf";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/**
 * True when a request may change state on the user's behalf.
 *
 * Session cookies are SameSite=Strict, so other sites cannot send them. As a
 * second layer, unsafe methods must come from this origin (Origin header, or
 * Sec-Fetch-Site: same-origin when a browser leaves Origin out) and carry the
 * custom header, which a cross-site form or a simple request cannot set. The
 * origin is QRZA_ADMIN_ORIGIN when set, else the request's own URL.
 */
export function isSameOriginWrite(request: NextRequest): boolean {
  if (SAFE_METHODS.has(request.method)) return true;
  if (request.headers.get(CSRF_HEADER) !== "1") return false;
  const origin = request.headers.get("origin");
  if (origin !== null) return origin === (adminOrigin() ?? request.nextUrl.origin);
  return request.headers.get("sec-fetch-site") === "same-origin";
}
