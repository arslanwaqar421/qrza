import type { NextRequest, NextResponse } from "next/server";

import { readBodyText } from "@/lib/server/body";
import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem, relay } from "@/lib/server/problem";
import { callAsUser, callFailed } from "@/lib/server/session";
import { stringFields } from "@/lib/server/start-session";

const MAX_BODY_BYTES = 4096;

/**
 * Change the signed-in user's password. The proxy never forwards /auth paths,
 * so this route sends only the two passwords on. The API ends every other
 * sign-in and stops the current access token; the session refreshes it on the
 * next call with its refresh token, which stays valid.
 */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return problem(415, "unsupported_media_type");
  }
  const raw = await readBodyText(request, MAX_BODY_BYTES);
  if (raw === null) return problem(413, "payload_too_large");
  const fields = stringFields(raw, ["current_password", "new_password"]);
  if (!fields) return problem(422, "validation_failed");

  let result;
  try {
    result = await callAsUser(request, {
      method: "POST",
      path: "/auth/password/change",
      body: JSON.stringify(fields),
      contentType: "application/json",
    });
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
