import { timingSafeEqual } from "node:crypto";

import { NextResponse, type NextRequest } from "next/server";

import { safeNextPath } from "@/lib/client/api";

import { isProduction } from "./config";
import { parseTokenPair, type TokenPair } from "./cookies";
import { NO_STORE } from "./problem";

/**
 * Google sign-in through this server (docs/decisions.md, 2026-12-22). The
 * start route asks the API where to send the browser; the API's answer carries
 * the state (in Google's URL) and a binding (X-OAuth-Binding header). Both go
 * into short-lived httpOnly cookies, never a URL or the browser's JavaScript,
 * with the page to return to afterwards (`?next=`, as password sign-in has).
 * Google sends the browser back to the callback route, which signs in only if
 * the state Google returned is the one in the cookie (login CSRF) and passes
 * the binding back to the API, which refuses a callback without it.
 *
 * Google's redirect is a cross-site navigation, so the strict session cookies
 * of a session already open in this browser do not come with it, and the
 * callback could not end that session at the API. The callback therefore keeps
 * the new tokens in a short-lived pending cookie (Lax, httpOnly) and sends the
 * browser to the sign-in page, whose same-origin POST to
 * /api/session/google/finish (with the strict cookies) ends the old session and
 * makes the pending tokens the session's.
 */

export const GOOGLE_AUTHORIZE_ORIGIN = "https://accounts.google.com";
/** As long as the API keeps a sign-in's state. */
export const OAUTH_COOKIE_SECONDS = 600;
/** How long a signed-in callback's tokens wait for the sign-in page to finish. */
export const PENDING_COOKIE_SECONDS = 120;
const TOKEN = /^[A-Za-z0-9_-]{20,256}$/;

function names(): { state: string; binding: string; next: string; pending: string } {
  const prefix = isProduction() ? "__Host-" : "";
  return {
    state: `${prefix}qrza_oauth_state`,
    binding: `${prefix}qrza_oauth_binding`,
    next: `${prefix}qrza_oauth_next`,
    pending: `${prefix}qrza_oauth_pending`,
  };
}

function cookieOptions(maxAge: number) {
  // Lax, not Strict: the cookies must come back on Google's redirect, a
  // cross-site top-level GET.
  return {
    httpOnly: true,
    secure: isProduction(),
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  };
}

/** A well-formed state or binding value, or null. */
export function oauthToken(value: string | null | undefined): string | null {
  return value && TOKEN.test(value) ? value : null;
}

export function setOAuthCookies(response: NextResponse, state: string, binding: string, next: string): void {
  const { state: stateName, binding: bindingName, next: nextName } = names();
  response.cookies.set(stateName, state, cookieOptions(OAUTH_COOKIE_SECONDS));
  response.cookies.set(bindingName, binding, cookieOptions(OAUTH_COOKIE_SECONDS));
  response.cookies.set(nextName, safeNextPath(next), cookieOptions(OAUTH_COOKIE_SECONDS));
}

export function readOAuthCookies(request: NextRequest): {
  state: string | null;
  binding: string | null;
  next: string;
} {
  const { state, binding, next } = names();
  return {
    state: oauthToken(request.cookies.get(state)?.value),
    binding: oauthToken(request.cookies.get(binding)?.value),
    next: safeNextPath(request.cookies.get(next)?.value),
  };
}

export function clearOAuthCookies(response: NextResponse): void {
  const { state, binding, next } = names();
  response.cookies.set(state, "", cookieOptions(0));
  response.cookies.set(binding, "", cookieOptions(0));
  response.cookies.set(next, "", cookieOptions(0));
}

/** Compares two strings in time that does not depend on where they differ. */
export function sameToken(a: string, b: string): boolean {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

/** A 303 to `location` (a path on this site or Google's sign-in page), never cached. */
export function redirect(location: string): NextResponse {
  return new NextResponse(null, {
    status: 303,
    headers: { ...NO_STORE, Location: location },
  });
}

/** Back to the sign-in page with an outcome it explains (`?google=`), keeping `next`. */
export function backToSignIn(outcome: string, next = "/"): NextResponse {
  const query = new URLSearchParams({ google: outcome });
  const path = safeNextPath(next);
  if (path !== "/") query.set("next", path);
  return redirect(`/sign-in?${query}`);
}

/** Keep a signed-in callback's tokens until the sign-in page finishes (see above). */
export function setPendingTokens(response: NextResponse, pair: TokenPair, now: Date = new Date()): void {
  const access_expires_at = now.getTime() + pair.expires_in * 1000;
  const value = Buffer.from(JSON.stringify({ ...pair, access_expires_at })).toString("base64url");
  response.cookies.set(names().pending, value, cookieOptions(PENDING_COOKIE_SECONDS));
}

/** The pending tokens, with expires_in counted from now, or null. */
export function readPendingTokens(request: NextRequest, now: Date = new Date()): TokenPair | null {
  const raw = request.cookies.get(names().pending)?.value;
  if (!raw) return null;
  let saved: unknown;
  try {
    saved = JSON.parse(Buffer.from(raw, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  const expiresAt = (saved as { access_expires_at?: unknown } | null)?.access_expires_at;
  if (typeof expiresAt !== "number" || !Number.isFinite(expiresAt)) return null;
  return parseTokenPair({
    ...(saved as object),
    expires_in: Math.floor((expiresAt - now.getTime()) / 1000),
  });
}

export function clearPendingTokens(response: NextResponse): void {
  response.cookies.set(names().pending, "", cookieOptions(0));
}

/**
 * Linking Google to the signed-in account (decisions.md, 2026-12-22) uses the
 * same redirect URI, so the callback tells the two flows apart by which cookie
 * holds the returned state. Its cookies are separate from the sign-in ones, so
 * the two flows never overwrite each other. As with sign-in, Google's return is
 * cross-site and brings no strict session cookies: the callback only keeps the
 * code, and the Account page's same-origin POST finishes the link.
 */
function linkNames(): { state: string; binding: string; code: string } {
  const prefix = isProduction() ? "__Host-" : "";
  return {
    state: `${prefix}qrza_link_state`,
    binding: `${prefix}qrza_link_binding`,
    code: `${prefix}qrza_link_code`,
  };
}

export function setLinkCookies(response: NextResponse, state: string, binding: string): void {
  const names = linkNames();
  response.cookies.set(names.state, state, cookieOptions(OAUTH_COOKIE_SECONDS));
  response.cookies.set(names.binding, binding, cookieOptions(OAUTH_COOKIE_SECONDS));
}

/** Keep the code Google returned until the Account page finishes the link. */
export function setLinkCode(response: NextResponse, code: string): void {
  response.cookies.set(linkNames().code, code, cookieOptions(PENDING_COOKIE_SECONDS));
}

export function readLinkCookies(request: NextRequest): {
  state: string | null;
  binding: string | null;
  code: string | null;
} {
  const names = linkNames();
  const code = request.cookies.get(names.code)?.value;
  return {
    state: oauthToken(request.cookies.get(names.state)?.value),
    binding: oauthToken(request.cookies.get(names.binding)?.value),
    code: code && code.length <= 2048 ? code : null,
  };
}

export function clearLinkCookies(response: NextResponse): void {
  const names = linkNames();
  for (const name of [names.state, names.binding, names.code]) {
    response.cookies.set(name, "", cookieOptions(0));
  }
}
