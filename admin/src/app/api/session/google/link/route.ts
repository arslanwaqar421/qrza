import { NextResponse, type NextRequest } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { GOOGLE_AUTHORIZE_ORIGIN, oauthToken, setLinkCookies } from "@/lib/server/google";
import { API_HEADERS, problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";

/**
 * Start linking Google: ask the API for Google's URL as the signed-in user,
 * keep the state and binding in httpOnly Lax cookies (never the browser's
 * JavaScript) and answer only `{url}`.
 */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  let result;
  try {
    result = await callAsUser(request, { method: "POST", path: "/auth/identities/google/authorize" });
  } catch (error) {
    return callFailed(error);
  }
  if (result.signedOut || !result.response) {
    const response = problem(401, "unauthenticated");
    clearTokens(response);
    return response;
  }
  const upstream = result.response;
  let response: NextResponse;
  try {
    response = await answer(upstream);
  } catch {
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}

async function answer(upstream: Response): Promise<NextResponse> {
  if (!upstream.ok) return relay(upstream, ["content-type", "retry-after"]);
  const body: unknown = await upstream.json().catch(() => null);
  const raw = (body as { authorization_url?: unknown } | null)?.authorization_url;
  let target: URL;
  try {
    target = new URL(typeof raw === "string" ? raw : "");
  } catch {
    return problem(502, "bad_upstream_response");
  }
  const state = oauthToken(target.searchParams.get("state"));
  const binding = oauthToken(upstream.headers.get("x-oauth-binding"));
  if (target.origin !== GOOGLE_AUTHORIZE_ORIGIN || !state || !binding) {
    return problem(502, "bad_upstream_response");
  }
  const response = NextResponse.json({ url: target.toString() }, { headers: API_HEADERS });
  setLinkCookies(response, state, binding);
  return response;
}
