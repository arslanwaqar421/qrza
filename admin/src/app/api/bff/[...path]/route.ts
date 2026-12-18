import { NextResponse, type NextRequest } from "next/server";

import { clearTokens, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { NO_STORE, problem } from "@/lib/server/problem";
import { toApiPath } from "@/lib/server/proxy-path";
import { callAsUser } from "@/lib/server/session";

/** Above the API's own request body cap, so the API stays the one that decides. */
const MAX_BODY_BYTES = 1_048_576;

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
    const declared = Number(request.headers.get("content-length") ?? "0");
    if (declared > MAX_BODY_BYTES) return problem(413, "payload_too_large");
    const text = await request.text();
    if (text.length > MAX_BODY_BYTES) return problem(413, "payload_too_large");
    body = text.length > 0 ? text : undefined;
    if (body !== undefined && !request.headers.get("content-type")?.startsWith("application/json")) {
      return problem(415, "unsupported_media_type");
    }
  }

  let result;
  try {
    result = await callAsUser(request, {
      method: request.method,
      path,
      search: request.nextUrl.search,
      body,
      contentType: body === undefined ? undefined : "application/json",
    });
  } catch {
    return problem(502, "api_unreachable");
  }
  if (result.signedOut || !result.response) {
    const response = problem(401, "unauthenticated");
    clearTokens(response);
    return response;
  }

  const upstream = result.response;
  const headers = new Headers(NO_STORE);
  for (const name of PASSED_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  const hasBody = upstream.status !== 204 && upstream.status !== 304;
  const response = new NextResponse(hasBody ? await upstream.arrayBuffer() : null, {
    status: upstream.status,
    headers,
  });
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const PUT = forward;
export const DELETE = forward;
