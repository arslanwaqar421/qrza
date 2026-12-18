import { NextResponse, type NextRequest } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { NO_STORE, problem } from "@/lib/server/problem";
import { callAsUser } from "@/lib/server/session";

/** The signed-in user's profile, or 401 when there is no session. */
export async function GET(request: NextRequest): Promise<NextResponse> {
  let result;
  try {
    result = await callAsUser(request, { method: "GET", path: "/me" });
  } catch {
    return problem(502, "api_unreachable");
  }
  if (result.signedOut || !result.response) {
    const response = problem(401, "unauthenticated");
    clearTokens(response);
    return response;
  }
  const response = new NextResponse(await result.response.text(), {
    status: result.response.status,
    headers: {
      ...NO_STORE,
      "Content-Type": result.response.headers.get("content-type") ?? "application/json",
    },
  });
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}
