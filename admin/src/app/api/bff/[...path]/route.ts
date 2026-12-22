import type { NextRequest, NextResponse } from "next/server";

import { readBodyText } from "@/lib/server/body";
import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem, relay } from "@/lib/server/problem";
import { toApiPath } from "@/lib/server/proxy-path";
import { callAsUser, callFailed } from "@/lib/server/session";

/** Above the API's own request body cap, so the API stays the one that decides. */
const MAX_BODY_BYTES = 1_048_576;

/** The API's ETags are a revision number in quotes; anything else is not passed on. */
const IF_MATCH = /^"[1-9][0-9]{0,8}"$/;

/** Only writes that replace, change or act on a revision carry a precondition to the API. */
const IF_MATCH_METHODS = new Set(["PUT", "PATCH", "POST"]);

/** The API's Idempotency-Key form (a UUID fits); sent only when recording a payment (POST). */
const IDEMPOTENCY_KEY = /^[A-Za-z0-9_-]{16,128}$/;

/** Response headers passed back to the browser; Set-Cookie and the rest are dropped. */
const PASSED_HEADERS = ["content-type", "etag", "retry-after", "x-request-id"];

type Context = { params: Promise<{ path: string[] }> };

/**
 * Forward a call from the admin UI to the QRZA API as the signed-in user. The
 * browser never sees a token: the access token comes from an httpOnly cookie.
 */
async function forward(request: NextRequest, context: Context): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const path = toApiPath((await context.params).path);
  if (path === null) return problem(404, "not_found");

  let body: string | undefined;
  if (request.method !== "GET" && request.method !== "DELETE") {
    const text = await readBodyText(request, MAX_BODY_BYTES);
    if (text === null) return problem(413, "payload_too_large");
    body = text.length > 0 ? text : undefined;
    if (body !== undefined && !request.headers.get("content-type")?.startsWith("application/json")) {
      return problem(415, "unsupported_media_type");
    }
  }

  const sentIfMatch = request.headers.get("if-match");
  const ifMatch =
    IF_MATCH_METHODS.has(request.method) && sentIfMatch !== null && IF_MATCH.test(sentIfMatch)
      ? sentIfMatch
      : undefined;

  const sentKey = request.headers.get("idempotency-key");
  const idempotencyKey =
    request.method === "POST" && sentKey !== null && IDEMPOTENCY_KEY.test(sentKey) ? sentKey : undefined;

  let result;
  try {
    result = await callAsUser(request, {
      method: request.method,
      path,
      search: request.nextUrl.search,
      body,
      contentType: body === undefined ? undefined : "application/json",
      ifMatch,
      idempotencyKey,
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
    response = await relay(result.response, PASSED_HEADERS);
  } catch {
    // The answer broke off mid-body; a refreshed pair must still be stored.
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
