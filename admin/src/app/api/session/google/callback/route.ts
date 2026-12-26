import type { NextRequest, NextResponse } from "next/server";

import { callBackend } from "@/lib/server/backend";
import {
  backToSignIn,
  clearLinkCookies,
  clearOAuthCookies,
  oauthToken,
  readLinkCookies,
  readOAuthCookies,
  redirect,
  sameToken,
  setLinkCode,
  setPendingTokens,
} from "@/lib/server/google";
import { restoreFrom, setRestore } from "@/lib/server/restore";
import { readSignIn } from "@/lib/server/start-session";

const CODE_MAX = 2048;
/** API refusals the sign-in page explains; anything else is oauth_failed. */
const EXPLAINED = new Set([
  "account_exists_link_required",
  "email_not_verified",
  "oauth_failed",
  "rate_limited",
  "service_unavailable",
]);

/**
 * Where Google sends the browser back. Signs in only when the state matches
 * this browser's cookie, with the binding passed back to the API. The new
 * tokens wait in the pending cookie for the sign-in page to finish (see
 * lib/server/google). The state, binding and next cookies are always cleared.
 */
export async function GET(request: NextRequest): Promise<NextResponse> {
  const params = request.nextUrl.searchParams;
  const linking = linkReturn(request);
  if (linking) return linking;
  const saved = readOAuthCookies(request);
  const finish = (outcome: string) => {
    const response = backToSignIn(outcome, saved.next);
    clearOAuthCookies(response);
    return response;
  };
  if (params.get("error") === "access_denied") return finish("cancelled");
  const state = oauthToken(params.get("state"));
  const code = params.get("code");
  if (!state || !code || code.length > CODE_MAX || !saved.state || !saved.binding) {
    return finish("oauth_failed");
  }
  if (!sameToken(state, saved.state)) return finish("oauth_failed");

  let upstream: Response;
  try {
    upstream = await callBackend({
      method: "GET",
      path: "/auth/oauth/google/callback",
      search: `?${new URLSearchParams({ code, state })}`,
      oauthBinding: saved.binding,
      from: request,
    });
  } catch {
    return finish("api_unreachable");
  }
  if (!upstream.ok) {
    const body: unknown = await upstream.json().catch(() => null);
    const restore = restoreFrom(body);
    if (restore) {
      const response = finish("account_closed");
      setRestore(response, restore);
      return response;
    }
    const refused = (body as { code?: unknown } | null)?.code;
    return finish(typeof refused === "string" && EXPLAINED.has(refused) ? refused : "oauth_failed");
  }
  const signedIn = await readSignIn(upstream);
  if (!signedIn) return finish("oauth_failed");
  // Not yet the session's: see lib/server/google. If the sign-in page never
  // finishes, the pending cookie expires but the API session it holds stays
  // alive until its refresh token expires.
  const response = finish("signed_in");
  setPendingTokens(response, signedIn.pair);
  return response;
}

/**
 * A return from linking Google (not signing in): the state Google returned is
 * the one in the link cookie. The API is not called, because Google's return
 * is cross-site and brings no session cookies; the code waits in a cookie for
 * the Account page's same-origin POST. Null when this is not a link.
 */
function linkReturn(request: NextRequest): NextResponse | null {
  const params = request.nextUrl.searchParams;
  const state = oauthToken(params.get("state"));
  const saved = readLinkCookies(request);
  if (!state || !saved.state || !sameToken(state, saved.state)) return null;
  if (params.get("error") === "access_denied") {
    const response = redirect("/account?google=cancelled");
    clearLinkCookies(response);
    return response;
  }
  const code = params.get("code");
  if (!code || code.length > CODE_MAX) {
    const response = redirect("/account?google=failed");
    clearLinkCookies(response);
    return response;
  }
  const response = redirect("/account?google=link");
  setLinkCode(response, code);
  return response;
}
