import type { NextRequest, NextResponse } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";

/** The signed-in user's profile, or 401 when there is no session. */
export async function GET(request: NextRequest): Promise<NextResponse> {
  let result;
  try {
    result = await callAsUser(request, { method: "GET", path: "/me" });
  } catch (error) {
    return callFailed(error);
  }
  if (result.signedOut || !result.response) {
    const response = problem(401, "unauthenticated");
    clearTokens(response);
    return response;
  }
  let response: NextResponse;
  try {
    response = await relay(result.response, ["content-type"]);
  } catch {
    // The answer broke off mid-body; a refreshed pair must still be stored.
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}
