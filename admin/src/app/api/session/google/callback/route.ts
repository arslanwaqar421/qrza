import type { NextRequest, NextResponse } from "next/server";

import { callBackend } from "@/lib/server/backend";
import {
  backToSignIn,
  clearOAuthCookies,
  oauthToken,
  readOAuthCookies,
  sameToken,
  setPendingTokens,
} from "@/lib/server/google";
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
