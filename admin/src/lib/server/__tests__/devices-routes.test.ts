import { beforeEach, describe, expect, it } from "vitest";

import { DELETE } from "@/app/api/session/devices/[id]/route";
import { GET } from "@/app/api/session/devices/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const ID = "6f1c2b9e-1d4a-4c39-9d8e-2a6b5c4d3e21";
const COOKIES = { qrza_at: "access-1", qrza_rt: "refresh-1" };
const ITEMS = { items: [{ id: ID, current: true }] };

function list(cookies: Record<string, string> = COOKIES) {
  return GET(request("/api/session/devices", { cookies }));
}

function remove(id = ID, headers: Record<string, string> = WRITE, cookies: Record<string, string> = COOKIES) {
  return DELETE(request(`/api/session/devices/${id}`, { method: "DELETE", headers, cookies }), {
    params: Promise.resolve({ id }),
  });
}

beforeEach(() => resetRefreshState());

describe("/api/session/devices", () => {
  it("lists with the bearer token and relays the answer", async () => {
    const api = mockApi(() => json(200, ITEMS));
    const response = await list();
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(ITEMS);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(api.requests.map((r) => `${r.method} ${r.path}`)).toEqual(["GET /api/v1/auth/sessions"]);
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
  });

  it("signs out a session with the bearer token and relays the 204", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await remove();
    expect(response.status).toBe(204);
    expect(api.requests.map((r) => `${r.method} ${r.path}`)).toEqual([`DELETE /api/v1/auth/sessions/${ID}`]);
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
  });

  it("relays session_not_found", async () => {
    mockApi(() => json(404, { code: "session_not_found" }, { "content-type": "application/problem+json" }));
    const response = await remove();
    expect(response.status).toBe(404);
    expect((await response.json()).code).toBe("session_not_found");
  });

  it("refuses a DELETE without the CSRF header", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await remove(ID, { origin: WRITE.origin });
    expect(response.status).toBe(403);
    expect((await response.json()).code).toBe("forbidden");
    expect(api.requests).toHaveLength(0);
  });

  it.each([["nope"], [".."], [`${ID}/x`], [`${ID}?all=1`]])("answers 404 for the id %s", async (id) => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await remove(id);
    expect(response.status).toBe(404);
    expect(api.requests).toHaveLength(0);
  });

  it("refreshes an expired access token and sets the new cookies, not a body", async () => {
    const api = mockApi((method, path) => (path === "/api/v1/auth/refresh" ? json(200, PAIR) : json(200, ITEMS)));
    const response = await list({ qrza_rt: "refresh-1" });
    expect(response.status).toBe(200);
    expect(api.requests.map((r) => r.path)).toEqual(["/api/v1/auth/refresh", "/api/v1/auth/sessions"]);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
    expect(await response.text()).not.toContain("access-2");
  });

  it.each([
    ["GET", () => list()],
    ["DELETE", () => remove()],
  ])("clears the cookies when the session is lost (%s)", async (_method, call) => {
    mockApi(() => json(401, { code: "invalid_token" }));
    const response = await call();
    expect(response.status).toBe(401);
    expect(response.headers.getSetCookie().join("\n")).toMatch(/qrza_at=;/);
  });

  it("answers 502 when the API can't be reached", async () => {
    mockApi(() => {
      throw new TypeError("fetch failed");
    });
    const response = await list();
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("api_unreachable");
  });
});
