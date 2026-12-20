import { beforeEach, describe, expect, it } from "vitest";

import { POST as change } from "@/app/api/session/password/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const BODY = JSON.stringify({ current_password: "old-password-1", new_password: "new-password-12" });

function call(init: { headers?: Record<string, string>; body?: string; cookies?: Record<string, string> } = {}) {
  return change(
    request("/api/session/password", {
      method: "POST",
      headers: init.headers ?? WRITE,
      body: init.body ?? BODY,
      cookies: init.cookies ?? { qrza_at: "access-1", qrza_rt: "refresh-1" },
    }),
  );
}

beforeEach(() => resetRefreshState());

describe("POST /api/session/password", () => {
  it("sends only the two passwords to the API as the signed-in user", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({
      body: JSON.stringify({ current_password: "old-password-1", new_password: "new-password-12", extra: "x" }),
    });
    expect(response.status).toBe(204);
    expect(api.requests).toHaveLength(1);
    expect(api.requests[0].method).toBe("POST");
    expect(api.requests[0].path).toBe("/api/v1/auth/password/change");
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
    expect(JSON.parse(String(api.requests[0].init.body))).toEqual({
      current_password: "old-password-1",
      new_password: "new-password-12",
    });
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("passes a wrong current password through", async () => {
    mockApi(() =>
      json(400, { code: "invalid_current_password" }, { "content-type": "application/problem+json" }),
    );
    const response = await call();
    expect(response.status).toBe(400);
    expect((await response.json()).code).toBe("invalid_current_password");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("refreshes an expired access token and stores the new pair", async () => {
    const api = mockApi((method, path) => (path === "/api/v1/auth/refresh" ? json(200, PAIR) : new Response(null, { status: 204 })));
    const response = await call({ cookies: { qrza_rt: "refresh-1" } });
    expect(response.status).toBe(204);
    expect(api.requests.map((r) => r.path)).toEqual(["/api/v1/auth/refresh", "/api/v1/auth/password/change"]);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("refuses a cross-site call", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({ headers: { "content-type": "application/json" } });
    expect(response.status).toBe(403);
    expect(api.requests).toHaveLength(0);
  });

  it("refuses a body that isn't JSON", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({ headers: { ...WRITE, "content-type": "text/plain" } });
    expect(response.status).toBe(415);
    expect(api.requests).toHaveLength(0);
  });

  it.each([
    ["{"],
    [JSON.stringify({ current_password: "a" })],
    [JSON.stringify({ current_password: 1, new_password: "b" })],
    [JSON.stringify(["a", "b"])],
  ])("answers 422 for %s", async (body) => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({ body });
    expect(response.status).toBe(422);
    expect(api.requests).toHaveLength(0);
  });

  it("answers 413 for an oversized body", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({ body: JSON.stringify({ current_password: "a".repeat(5000), new_password: "b" }) });
    expect(response.status).toBe(413);
    expect(api.requests).toHaveLength(0);
  });

  it("answers 401 and clears cookies with no session", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call({ cookies: {} });
    expect(response.status).toBe(401);
    expect(api.requests).toHaveLength(0);
  });
});
