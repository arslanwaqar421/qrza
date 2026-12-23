import { NextResponse, type NextRequest } from "next/server";

import { setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { clearPendingTokens, readPendingTokens } from "@/lib/server/google";
import { API_HEADERS, problem } from "@/lib/server/problem";
import { revokeCurrent } from "@/lib/server/start-session";

/**
 * Finish a Google sign-in from the sign-in page: a same-origin write, so the
 * strict cookies of any session already open here come with it and that
 * session is ended at the API before the pending tokens become the session's.
 */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const pair = readPendingTokens(request);
  if (!pair || pair.expires_in <= 0) {
    const refused = problem(401, "oauth_failed");
    clearPendingTokens(refused);
    return refused;
  }
  await revokeCurrent(request);
  const response = new NextResponse(null, {
    status: 204,
    headers: API_HEADERS,
  });
  setTokens(response, pair);
  clearPendingTokens(response);
  return response;
}
