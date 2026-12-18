import { NextRequest } from "next/server";
import { vi } from "vitest";

export const ORIGIN = "http://admin.test";

export function request(
  path: string,
  init: { method?: string; headers?: Record<string, string>; body?: string; cookies?: Record<string, string> } = {},
): NextRequest {
  const headers = new Headers(init.headers);
  if (init.cookies) {
    headers.set(
      "cookie",
      Object.entries(init.cookies)
        .map(([k, v]) => `${k}=${v}`)
        .join("; "),
    );
  }
  return new NextRequest(`${ORIGIN}${path}`, {
    method: init.method ?? "GET",
    headers,
    body: init.body,
  });
}

/** Headers of a same-origin write from the admin UI. */
export const WRITE = { origin: ORIGIN, "x-qrza-csrf": "1", "content-type": "application/json" };

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

export const PAIR = {
  token_type: "Bearer",
  access_token: "access-2",
  expires_in: 900,
  refresh_token: "refresh-2",
  refresh_expires_at: new Date(Date.now() + 30 * 86400_000).toISOString(),
};

export interface ApiCall {
  method: string;
  path: string;
  init: RequestInit;
}

/**
 * Replace global fetch with a handler keyed on "METHOD /path". Every call is
 * recorded in `requests`; assert on them after the route returns, because a
 * handler that throws becomes the route's own 502.
 */
export function mockApi(
  handler: (method: string, path: string, init: RequestInit) => Response | Promise<Response>,
) {
  const requests: ApiCall[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    const call = { method: init.method ?? "GET", path: url.pathname + url.search, init };
    requests.push(call);
    return handler(call.method, call.path, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  return Object.assign(fetchMock, { requests });
}

export function authHeader(init: RequestInit): string | null {
  return new Headers(init.headers).get("authorization");
}
