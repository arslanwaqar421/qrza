import { beforeEach, describe, expect, it } from "vitest";

import { GET as proxyGet, POST as proxyPost } from "@/app/api/bff/[...path]/route";
import { POST as login } from "@/app/api/session/login/route";
import { POST as logout } from "@/app/api/session/logout/route";
import { GET as session } from "@/app/api/session/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const USER = { id: "u1", email: "a@b.pk", display_name: "Ayesha" };

function params(path: string[]) {
  return { params: Promise.resolve({ path }) };
}

beforeEach(() => resetRefreshState());

describe("POST /api/session/login", () => {
  it("stores tokens in cookies and returns only the user", async () => {
    const api = mockApi((method, path) => {
      expect(`${method} ${path}`).toBe("POST /api/v1/auth/login");
      return json(200, { ...PAIR, user: USER });
    });
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: WRITE,
        body: JSON.stringify({ email: "a@b.pk", password: "pw" }),
      }),
    );
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).toEqual({ user: USER });
    expect(JSON.stringify(body)).not.toContain("access-2");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
    expect(api).toHaveBeenCalledTimes(1);
  });

  it("passes the API's refusal through without cookies", async () => {
    mockApi(() => json(401, { code: "invalid_credentials" }, { "content-type": "application/problem+json" }));
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: WRITE,
        body: JSON.stringify({ email: "a@b.pk", password: "bad" }),
      }),
    );
    expect(response.status).toBe(401);
    expect((await response.json()).code).toBe("invalid_credentials");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("refuses a cross-site sign-in", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: { ...WRITE, origin: "https://evil.test" },
        body: JSON.stringify({ email: "a@b.pk", password: "pw" }),
      }),
    );
    expect(response.status).toBe(403);
    expect(api).not.toHaveBeenCalled();
  });

  it("refuses a malformed body", async () => {
    mockApi(() => json(200, {}));
    const response = await login(
      request("/api/session/login", { method: "POST", headers: WRITE, body: "{" }),
    );
    expect(response.status).toBe(400);
  });
});

describe("GET /api/session", () => {
  it("answers 401 and clears cookies with no session", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await session(request("/api/session"));
    expect(response.status).toBe(401);
    expect(api).not.toHaveBeenCalled();
  });

  it("refreshes an expired access cookie and stores the new pair", async () => {
    const api = mockApi((method, path, init) => {
      if (path === "/api/v1/auth/refresh") {
        expect(JSON.parse(String(init.body))).toEqual({ refresh_token: "refresh-1" });
        return json(200, PAIR);
      }
      expect(authHeader(init)).toBe("Bearer access-2");
      return json(200, USER);
    });
    const response = await session(request("/api/session", { cookies: { qrza_rt: "refresh-1" } }));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(USER);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_rt=refresh-2");
    expect(api).toHaveBeenCalledTimes(2);
  });

  it("signs out when the refresh is refused", async () => {
    mockApi(() => json(401, { code: "invalid_refresh_token" }));
    const response = await session(request("/api/session", { cookies: { qrza_rt: "stale" } }));
    expect(response.status).toBe(401);
    expect(response.headers.getSetCookie().join("\n")).toMatch(/qrza_rt=;/);
  });
});

describe("/api/bff proxy", () => {
  it("forwards a read with the bearer token and no cookies", async () => {
    const api = mockApi((method, path, init) => {
      expect(`${method} ${path}`).toBe("GET /api/v1/workspaces?limit=10");
      expect(authHeader(init)).toBe("Bearer access-1");
      expect(new Headers(init.headers).get("cookie")).toBeNull();
      return json(200, { items: [] }, { "set-cookie": "evil=1" });
    });
    const response = await proxyGet(
      request("/api/bff/workspaces?limit=10", { cookies: { qrza_at: "access-1", qrza_rt: "r" } }),
      params(["workspaces"]),
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ items: [] });
    expect(response.headers.getSetCookie()).toHaveLength(0);
    expect(api).toHaveBeenCalledTimes(1);
  });

  it("refreshes once on a 401 and retries", async () => {
    let calls = 0;
    mockApi((method, path, init) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      calls += 1;
      return authHeader(init) === "Bearer access-2" ? json(200, { ok: true }) : json(401, {});
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "access-1", qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(200);
    expect(calls).toBe(2);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("refuses an auth path, a traversal and a cross-site write", async () => {
    const api = mockApi(() => json(200, {}));
    const cookies = { qrza_at: "a", qrza_rt: "r" };
    expect((await proxyGet(request("/api/bff/auth/refresh", { cookies }), params(["auth", "refresh"]))).status).toBe(404);
    expect((await proxyGet(request("/api/bff/x", { cookies }), params(["..", "health"]))).status).toBe(404);
    const crossSite = request("/api/bff/workspaces", {
      method: "POST",
      cookies,
      headers: { ...WRITE, origin: "https://evil.test" },
      body: "{}",
    });
    expect((await proxyPost(crossSite, params(["workspaces"]))).status).toBe(403);
    expect(api).not.toHaveBeenCalled();
  });

  it("forwards a JSON write and refuses other bodies", async () => {
    const api = mockApi((method, path, init) => {
      expect(`${method} ${path}`).toBe("POST /api/v1/workspaces");
      expect(init.body).toBe('{"name":"Flat 4"}');
      return json(201, { id: "w1" });
    });
    const cookies = { qrza_at: "a", qrza_rt: "r" };
    const ok = await proxyPost(
      request("/api/bff/workspaces", { method: "POST", cookies, headers: WRITE, body: '{"name":"Flat 4"}' }),
      params(["workspaces"]),
    );
    expect(ok.status).toBe(201);
    const form = await proxyPost(
      request("/api/bff/workspaces", {
        method: "POST",
        cookies,
        headers: { ...WRITE, "content-type": "text/plain" },
        body: "name=x",
      }),
      params(["workspaces"]),
    );
    expect(form.status).toBe(415);
    expect(api).toHaveBeenCalledTimes(1);
  });

  it("answers 502 when the API is down", async () => {
    mockApi(() => {
      throw new TypeError("fetch failed");
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "a" } }),
      params(["me"]),
    );
    expect(response.status).toBe(502);
  });
});

describe("POST /api/session/logout", () => {
  it("revokes at the API and clears cookies", async () => {
    const api = mockApi((method, path, init) => {
      expect(`${method} ${path}`).toBe("POST /api/v1/auth/logout");
      expect(authHeader(init)).toBe("Bearer a");
      return new Response(null, { status: 204 });
    });
    const response = await logout(
      request("/api/session/logout", { method: "POST", headers: WRITE, cookies: { qrza_at: "a", qrza_rt: "r" } }),
    );
    expect(response.status).toBe(204);
    expect(response.headers.getSetCookie()).toHaveLength(2);
    expect(api).toHaveBeenCalledTimes(1);
  });

  it("clears cookies even when the API is down", async () => {
    mockApi(() => {
      throw new TypeError("fetch failed");
    });
    const response = await logout(
      request("/api/session/logout", { method: "POST", headers: WRITE, cookies: { qrza_at: "a" } }),
    );
    expect(response.status).toBe(204);
    expect(response.headers.getSetCookie()).toHaveLength(2);
  });
});
