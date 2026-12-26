import type { NextRequest, NextResponse } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { clearLinkCookies, readLinkCookies } from "@/lib/server/google";
import { problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";

/**
 * Finish linking Google from the Account page: a same-origin write, so the
 * strict session cookies come with it. The code, state and binding all come
 * from this browser's httpOnly cookies, which are cleared whatever the answer.
 */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const saved = readLinkCookies(request);
  if (!saved.state || !saved.binding || !saved.code) {
    const refused = problem(400, "oauth_failed");
    clearLinkCookies(refused);
    return refused;
  }
  let result;
  try {
    result = await callAsUser(request, {
      method: "POST",
      path: "/auth/identities/google/finish",
      body: JSON.stringify({ code: saved.code, state: saved.state }),
      contentType: "application/json",
      oauthBinding: saved.binding,
    });
  } catch (error) {
    const failed = callFailed(error);
    clearLinkCookies(failed);
    return failed;
  }
  let response: NextResponse;
  if (result.signedOut || !result.response) {
    response = problem(401, "unauthenticated");
    clearTokens(response);
  } else {
    try {
      response = await relay(result.response, ["content-type", "retry-after"]);
    } catch {
      response = problem(502, "api_unreachable");
    }
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  clearLinkCookies(response);
  return response;
}
