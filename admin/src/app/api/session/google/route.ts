import type { NextRequest, NextResponse } from "next/server";

import { safeNextPath } from "@/lib/client/api";
import { callBackend } from "@/lib/server/backend";
import { backToSignIn, GOOGLE_AUTHORIZE_ORIGIN, oauthToken, redirect, setOAuthCookies } from "@/lib/server/google";

/**
 * Start a Google sign-in: ask the API where to send the browser, keep the
 * state and binding (and where to go afterwards) in httpOnly cookies, and
 * send the browser to Google.
 */
export async function GET(request: NextRequest): Promise<NextResponse> {
  const next = safeNextPath(request.nextUrl.searchParams.get("next"));
  let upstream: Response;
  try {
    upstream = await callBackend({
      method: "GET",
      path: "/auth/oauth/google/authorize",
      from: request,
    });
  } catch {
    return backToSignIn("api_unreachable", next);
  }
  await upstream.body?.cancel();
  if (upstream.status === 404) return backToSignIn("unavailable", next);
  if (upstream.status === 429) return backToSignIn("rate_limited", next);
  if (upstream.status !== 302) return backToSignIn("service_unavailable", next);

  let target: URL;
  try {
    target = new URL(upstream.headers.get("location") ?? "");
  } catch {
    return backToSignIn("service_unavailable", next);
  }
  const state = oauthToken(target.searchParams.get("state"));
  const binding = oauthToken(upstream.headers.get("x-oauth-binding"));
  if (target.origin !== GOOGLE_AUTHORIZE_ORIGIN || !state || !binding) {
    return backToSignIn("service_unavailable", next);
  }
  const response = redirect(target.toString());
  setOAuthCookies(response, state, binding, next);
  return response;
}
