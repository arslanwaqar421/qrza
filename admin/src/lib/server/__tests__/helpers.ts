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

/** Replace global fetch with a handler keyed on "METHOD /path". */
export function mockApi(handler: (method: string, path: string, init: RequestInit) => Response) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    return handler(init.method ?? "GET", url.pathname + url.search, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function authHeader(init: RequestInit): string | null {
  return new Headers(init.headers).get("authorization");
}
