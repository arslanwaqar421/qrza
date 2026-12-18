import { NextResponse } from "next/server";

/** Same Cache-Control the API sends with tokens: nothing here is ever cached. */
export const NO_STORE = { "Cache-Control": "no-store", Pragma: "no-cache" };

/**
 * Headers on every /api/session and /api/bff response: never cached, and never
 * rendered as a page even if a body were mistaken for HTML.
 */
export const API_HEADERS = {
  ...NO_STORE,
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
  "X-Content-Type-Options": "nosniff",
};

/** An RFC 9457 problem response, in the API's own shape, from the admin server. */
export function problem(
  status: number,
  code: string,
  detail?: string,
  headers: Record<string, string> = {},
): NextResponse {
  return NextResponse.json(
    { type: "about:blank", status, code, ...(detail ? { detail } : {}) },
    { status, headers: { ...API_HEADERS, ...headers, "Content-Type": "application/problem+json" } },
  );
}

const JSON_TYPES = new Set(["application/json", "application/problem+json"]);

/**
 * The API's answer for the browser: the listed headers plus API_HEADERS, and the
 * body only when it is empty or JSON. Anything else is a 502.
 */
export async function relay(upstream: Response, passed: readonly string[]): Promise<NextResponse> {
  const headers = new Headers(API_HEADERS);
  for (const name of passed) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  if (upstream.status === 204 || upstream.status === 304) {
    await upstream.body?.cancel();
    return new NextResponse(null, { status: upstream.status, headers });
  }
  const body = await upstream.arrayBuffer();
  if (body.byteLength === 0) return new NextResponse(null, { status: upstream.status, headers });
  const type = upstream.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (!type || !JSON_TYPES.has(type)) return problem(502, "bad_upstream_response");
  return new NextResponse(body, { status: upstream.status, headers });
}
