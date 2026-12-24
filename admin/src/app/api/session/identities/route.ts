import { NextResponse, type NextRequest } from "next/server";

import { googleSignInEnabled } from "@/lib/server/config";
import { clearTokens, setTokens } from "@/lib/server/cookies";
import { API_HEADERS, problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";

/**
 * The signed-in user's sign-in methods (GET /auth/identities), plus whether
 * this admin offers Google at all, so the Account page knows whether to show
 * "Link Google".
 */
export async function GET(request: NextRequest): Promise<NextResponse> {
  let result;
  try {
    result = await callAsUser(request, { method: "GET", path: "/auth/identities" });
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
    if (result.response.ok) {
      const body: unknown = await result.response.json();
      if (typeof body !== "object" || body === null) throw new Error("unexpected body");
      response = NextResponse.json(
        { ...body, google_available: googleSignInEnabled() },
        { headers: API_HEADERS },
      );
    } else {
      response = await relay(result.response, ["content-type", "retry-after"]);
    }
  } catch {
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}
