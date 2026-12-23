import { timingSafeEqual } from "node:crypto";

import { NextResponse, type NextRequest } from "next/server";

import { isProduction } from "./config";
import { NO_STORE } from "./problem";

/**
 * Google sign-in through this server (docs/decisions.md, 2026-12-22). The
 * start route asks the API where to send the browser; the API's answer carries
 * the state (in Google's URL) and a binding (X-OAuth-Binding header). Both go
 * into short-lived httpOnly cookies, never a URL or the browser's JavaScript.
 * Google sends the browser back to the callback route, which signs in only if
 * the state Google returned is the one in the cookie (login CSRF) and passes
 * the binding back to the API, which refuses a callback without it.
 */

export const GOOGLE_AUTHORIZE_ORIGIN = "https://accounts.google.com";
/** As long as the API keeps a sign-in's state. */
export const OAUTH_COOKIE_SECONDS = 600;
const TOKEN = /^[A-Za-z0-9_-]{20,256}$/;

function names(): { state: string; binding: string } {
  const prefix = isProduction() ? "__Host-" : "";
  return {
    state: `${prefix}qrza_oauth_state`,
    binding: `${prefix}qrza_oauth_binding`,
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

export function setOAuthCookies(
  response: NextResponse,
  state: string,
  binding: string,
): void {
  const { state: stateName, binding: bindingName } = names();
  response.cookies.set(stateName, state, cookieOptions(OAUTH_COOKIE_SECONDS));
  response.cookies.set(
    bindingName,
    binding,
    cookieOptions(OAUTH_COOKIE_SECONDS),
  );
}

export function readOAuthCookies(request: NextRequest): {
  state: string | null;
  binding: string | null;
} {
  const { state, binding } = names();
  return {
    state: oauthToken(request.cookies.get(state)?.value),
    binding: oauthToken(request.cookies.get(binding)?.value),
  };
}

export function clearOAuthCookies(response: NextResponse): void {
  const { state, binding } = names();
  response.cookies.set(state, "", cookieOptions(0));
  response.cookies.set(binding, "", cookieOptions(0));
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

/** Back to the sign-in page with an outcome it explains (`?google=`). */
export function backToSignIn(outcome: string): NextResponse {
  return redirect(`/sign-in?google=${encodeURIComponent(outcome)}`);
}
