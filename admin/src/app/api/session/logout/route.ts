import { NextResponse, type NextRequest } from "next/server";

import { clearTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { NO_STORE, problem } from "@/lib/server/problem";
import { callAsUser } from "@/lib/server/session";

/** Sign out: revoke the session at the API (best effort) and always drop the cookies. */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  try {
    await callAsUser(request, { method: "POST", path: "/auth/logout" });
  } catch {
    // The cookies are cleared anyway; an unreachable API cannot keep a session here.
  }
  const response = new NextResponse(null, { status: 204, headers: NO_STORE });
  clearTokens(response);
  return response;
}
