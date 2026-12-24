import type { NextRequest, NextResponse } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";

/** Unlink Google from the signed-in account (DELETE /auth/identities/google). */
export async function DELETE(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  let result;
  try {
    result = await callAsUser(request, { method: "DELETE", path: "/auth/identities/google" });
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
    response = await relay(result.response, ["content-type", "retry-after"]);
  } catch {
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}
