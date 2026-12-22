import { beforeEach, describe, expect, it } from "vitest";

import packageJson from "../../../../package.json";

import * as proxy from "@/app/api/bff/[...path]/route";
import { POST as login } from "@/app/api/session/login/route";
import { POST as logout } from "@/app/api/session/logout/route";
import { GET as session } from "@/app/api/session/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const { GET: proxyGet, POST: proxyPost } = proxy;

const USER = { id: "u1", email: "a@b.pk", display_name: "Ayesha" };

function params(path: string[]) {
  return { params: Promise.resolve({ path }) };
}

function signIn(body: string = JSON.stringify({ email: "a@b.pk", password: "pw" })) {
  return login(request("/api/session/login", { method: "POST", headers: WRITE, body }));
}

/** True when both session cookies are cleared (empty value, Max-Age=0). */
function clearsBoth(response: Response): boolean {
  const cookies = response.headers.getSetCookie();
  return (
    cookies.length === 2 &&
    cookies.some((c) => /^qrza_at=;/.test(c) && /Max-Age=0/.test(c)) &&
    cookies.some((c) => /^qrza_rt=;/.test(c) && /Max-Age=0/.test(c))
  );
}

beforeEach(() => resetRefreshState());

describe("POST /api/session/login", () => {
  it("stores tokens in cookies and returns only the user", async () => {
    const api = mockApi(() => json(200, { ...PAIR, user: USER }));
    const response = await signIn();
    expect(api.requests.map((c) => `${c.method} ${c.path}`)).toEqual(["POST /api/v1/auth/login"]);
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).toEqual({ user: USER });
    expect(JSON.stringify(body)).not.toContain("access-2");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("passes the API's refusal through without cookies", async () => {
    mockApi(() =>
      json(429, { code: "rate_limited" }, { "content-type": "application/problem+json", "retry-after": "30" }),
    );
    const response = await signIn();
    expect(response.status).toBe(429);
    expect((await response.json()).code).toBe("rate_limited");
    expect(response.headers.get("retry-after")).toBe("30");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it.each([
    [{ ...PAIR }],
    [{ ...PAIR, user: "u1" }],
    [{ ...PAIR, access_token: 7, user: USER }],
    [{ ...PAIR, expires_in: "900", user: USER }],
    [{ ...PAIR, refresh_expires_at: "soon", user: USER }],
  ])("answers 502 without cookies for a sign-in answer like %j", async (answer) => {
    mockApi(() => json(200, answer));
    const response = await signIn();
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("bad_upstream_response");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("revokes the session it replaces before storing the new pair", async () => {
    const api = mockApi((method, path) =>
      path === "/api/v1/auth/logout" ? new Response(null, { status: 204 }) : json(200, { ...PAIR, user: USER }),
    );
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: WRITE,
        cookies: { qrza_at: "old-access", qrza_rt: "old-refresh" },
        body: JSON.stringify({ email: "a@b.pk", password: "pw" }),
      }),
    );
    expect(response.status).toBe(200);
    expect(api.requests.map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /api/v1/auth/login",
      "POST /api/v1/auth/logout",
    ]);
    expect(authHeader(api.requests[1].init)).toBe("Bearer old-access");
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_rt=refresh-2");
  });

  it("still signs in when revoking the replaced session fails", async () => {
    mockApi((method, path) => {
      if (path === "/api/v1/auth/logout") throw new TypeError("fetch failed");
      return json(200, { ...PAIR, user: USER });
    });
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: WRITE,
        cookies: { qrza_at: "old-access" },
        body: JSON.stringify({ email: "a@b.pk", password: "pw" }),
      }),
    );
    expect(response.status).toBe(200);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("keeps the current session when the sign-in is refused", async () => {
    const api = mockApi(() => json(401, { code: "invalid_credentials" }));
    const response = await login(
      request("/api/session/login", {
        method: "POST",
        headers: WRITE,
        cookies: { qrza_at: "old-access", qrza_rt: "old-refresh" },
        body: JSON.stringify({ email: "a@b.pk", password: "pw" }),
      }),
    );
    expect(response.status).toBe(401);
    expect(api.requests.map((c) => c.path)).toEqual(["/api/v1/auth/login"]);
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
    expect((await signIn("{")).status).toBe(400);
  });

  it("refuses a body over 4096 bytes without calling the API", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await signIn(JSON.stringify({ email: "a@b.pk", password: "p".repeat(5000) }));
    expect(response.status).toBe(413);
    expect(api).not.toHaveBeenCalled();
  });
});

describe("GET /api/session", () => {
  it("answers 401 and clears cookies with no session", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await session(request("/api/session"));
    expect(response.status).toBe(401);
    expect(clearsBoth(response)).toBe(true);
    expect(response.headers.get("content-security-policy")).toContain("sandbox");
    expect(api).not.toHaveBeenCalled();
  });

  it("refreshes an expired access cookie and stores the new pair", async () => {
    const api = mockApi((method, path) =>
      path === "/api/v1/auth/refresh" ? json(200, PAIR) : json(200, USER),
    );
    const response = await session(request("/api/session", { cookies: { qrza_rt: "refresh-1" } }));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(USER);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_rt=refresh-2");
    const [refresh, me] = api.requests;
    expect(refresh.path).toBe("/api/v1/auth/refresh");
    expect(JSON.parse(String(refresh.init.body))).toEqual({ refresh_token: "refresh-1" });
    expect(me.path).toBe("/api/v1/me");
    expect(authHeader(me.init)).toBe("Bearer access-2");
    expect(api.requests).toHaveLength(2);
  });

  it("signs out when the refresh is refused", async () => {
    mockApi(() => json(401, { code: "invalid_refresh_token" }));
    const response = await session(request("/api/session", { cookies: { qrza_rt: "stale" } }));
    expect(response.status).toBe(401);
    expect(clearsBoth(response)).toBe(true);
  });

  it.each([
    ["a 5xx", () => json(500, { code: "internal" })],
    ["a 429", () => json(429, { code: "rate_limited" }, { "retry-after": "7" })],
    ["an unreadable answer", () => json(200, { access_token: "x" })],
    [
      "a network error",
      () => {
        throw new TypeError("fetch failed");
      },
    ],
  ])("keeps the cookies and answers 503 on %s from the refresh", async (_, answer) => {
    mockApi(answer);
    const response = await session(request("/api/session", { cookies: { qrza_rt: "refresh-1" } }));
    expect(response.status).toBe(503);
    expect((await response.json()).code).toBe("session_refresh_unavailable");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("stores the new pair when the call after a refresh fails", async () => {
    mockApi((method, path) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      throw new TypeError("fetch failed");
    });
    const response = await session(request("/api/session", { cookies: { qrza_rt: "refresh-1" } }));
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("api_unreachable");
    const cookies = response.headers.getSetCookie().join("\n");
    expect(cookies).toContain("qrza_at=access-2");
    expect(cookies).toContain("qrza_rt=refresh-2");
  });

  it("passes the API's Retry-After on with a 503", async () => {
    mockApi(() => json(429, { code: "rate_limited" }, { "retry-after": "7" }));
    const response = await session(request("/api/session", { cookies: { qrza_rt: "refresh-1" } }));
    expect(response.headers.get("retry-after")).toBe("7");
  });
});

describe("/api/bff proxy", () => {
  it("forwards a read with the bearer token and no cookies", async () => {
    const api = mockApi(() => json(200, { items: [] }, { "set-cookie": "evil=1" }));
    const response = await proxyGet(
      request("/api/bff/workspaces?limit=10", { cookies: { qrza_at: "access-1", qrza_rt: "r" } }),
      params(["workspaces"]),
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ items: [] });
    expect(response.headers.getSetCookie()).toHaveLength(0);
    expect(response.headers.get("content-security-policy")).toBe(
      "default-src 'none'; frame-ancestors 'none'; sandbox",
    );
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(api.requests).toHaveLength(1);
    const [call] = api.requests;
    expect(`${call.method} ${call.path}`).toBe("GET /api/v1/workspaces?limit=10");
    expect(authHeader(call.init)).toBe("Bearer access-1");
    expect(new Headers(call.init.headers).get("cookie")).toBeNull();
    expect(new Headers(call.init.headers).get("x-client")).toBe(`admin-web/${packageJson.version}`);
  });

  it("says which client it is on sign-in too", async () => {
    const api = mockApi(() => json(200, { ...PAIR, user: USER }));
    await signIn();
    expect(new Headers(api.requests[0].init.headers).get("x-client")).toMatch(/^admin-web\/\d+\.\d+\.\d+$/);
  });

  it("refreshes once on a 401 and retries", async () => {
    const api = mockApi((method, path, init) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      return authHeader(init) === "Bearer access-2" ? json(200, { ok: true }) : json(401, {});
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "access-1", qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(200);
    expect(api.requests.map((c) => c.path)).toEqual(["/api/v1/me", "/api/v1/auth/refresh", "/api/v1/me"]);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("cancels the body of the first 401 before retrying", async () => {
    let cancelled = false;
    mockApi((method, path, init) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      if (authHeader(init) === "Bearer access-2") return json(200, { ok: true });
      const body = new ReadableStream({
        cancel() {
          cancelled = true;
        },
      });
      return new Response(body, { status: 401, headers: { "content-type": "application/json" } });
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "access-1", qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(200);
    expect(cancelled).toBe(true);
  });

  it("keeps the cookies and answers 503 when a needed refresh fails for now", async () => {
    mockApi((method, path) => (path === "/api/v1/auth/refresh" ? json(502, {}) : json(401, {})));
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "access-1", qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(503);
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("stores the new pair when the retry after a refresh fails", async () => {
    mockApi((method, path, init) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      if (authHeader(init) === "Bearer access-2") throw new DOMException("timed out", "TimeoutError");
      return json(401, {});
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "access-1", qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(502);
    const cookies = response.headers.getSetCookie().join("\n");
    expect(cookies).toContain("qrza_at=access-2");
    expect(cookies).toContain("qrza_rt=refresh-2");
  });

  it("stores the new pair when the answer after a refresh breaks off", async () => {
    mockApi((method, path) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      const body = new ReadableStream({
        start(controller) {
          controller.error(new TypeError("terminated"));
        },
      });
      return new Response(body, { status: 200, headers: { "content-type": "application/json" } });
    });
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_rt: "refresh-1" } }),
      params(["me"]),
    );
    expect(response.status).toBe(502);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_rt=refresh-2");
  });

  it("answers 502 for a body that is not JSON", async () => {
    mockApi(() => new Response("<script>alert(1)</script>", { headers: { "content-type": "text/html" } }));
    const response = await proxyGet(
      request("/api/bff/me", { cookies: { qrza_at: "a" } }),
      params(["me"]),
    );
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("bad_upstream_response");
  });

  it("passes a problem+json answer and an empty 204 through", async () => {
    mockApi((method) =>
      method === "DELETE"
        ? new Response(null, { status: 204 })
        : json(404, { code: "not_found" }, { "content-type": "application/problem+json" }),
    );
    const cookies = { qrza_at: "a" };
    const missing = await proxyGet(request("/api/bff/x", { cookies }), params(["x"]));
    expect(missing.status).toBe(404);
    expect((await missing.json()).code).toBe("not_found");
    const removed = await proxy.DELETE(
      request("/api/bff/x", { method: "DELETE", cookies, headers: WRITE }),
      params(["x"]),
    );
    expect(removed.status).toBe(204);
  });

  it("forwards an expense ETag as If-Match and drops anything else", async () => {
    const api = mockApi(() => json(200, {}, { etag: '"4"' }));
    const cookies = { qrza_at: "a" };
    const send = (ifMatch: string) =>
      proxy.POST(
        request("/api/bff/x/reverse", { method: "POST", cookies, headers: { ...WRITE, "if-match": ifMatch }, body: "{}" }),
        params(["x", "reverse"]),
      );
    const sent = await send('"3"');
    expect(sent.headers.get("etag")).toBe('"4"');
    await send("*");
    await send('"3", "4"');
    const forwarded = api.requests.map((call) => new Headers(call.init.headers).get("if-match"));
    expect(forwarded).toEqual(['"3"', null, null]);
  });

  it("forwards an expense edit as PUT", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await proxy.PUT(
      request("/api/bff/x", { method: "PUT", cookies: { qrza_at: "a" }, headers: { ...WRITE, "if-match": '"2"' }, body: "{}" }),
      params(["x"]),
    );
    expect(response.status).toBe(200);
    expect(api.requests[0].method).toBe("PUT");
    expect(new Headers(api.requests[0].init.headers).get("if-match")).toBe('"2"');
  });

  it("forwards If-Match only on a write", async () => {
    const api = mockApi(() => json(200, {}));
    const cookies = { qrza_at: "a" };
    await proxyGet(request("/api/bff/x", { cookies, headers: { "if-match": '"3"' } }), params(["x"]));
    await proxy.DELETE(
      request("/api/bff/x", { method: "DELETE", cookies, headers: { ...WRITE, "if-match": '"3"' } }),
      params(["x"]),
    );
    await proxy.PATCH(
      request("/api/bff/x", { method: "PATCH", cookies, headers: { ...WRITE, "if-match": '"3"' }, body: "{}" }),
      params(["x"]),
    );
    await proxyPost(
      request("/api/bff/x", { method: "POST", cookies, headers: { ...WRITE, "if-match": '"3"' }, body: "{}" }),
      params(["x"]),
    );
    const forwarded = api.requests.map((call) => [call.method, new Headers(call.init.headers).get("if-match")]);
    expect(forwarded).toEqual([
      ["GET", null],
      ["DELETE", null],
      ["PATCH", '"3"'],
      ["POST", '"3"'],
    ]);
  });

  it("forwards a well-formed Idempotency-Key on POST only", async () => {
    const api = mockApi(() => json(201, {}));
    const cookies = { qrza_at: "a" };
    const key = "0b6f3c2e-8d1a-4f5b-9c7e-2a4d6f8b1c3e";
    const post = (value: string) =>
      proxyPost(
        request("/api/bff/settlements", { method: "POST", cookies, headers: { ...WRITE, "idempotency-key": value }, body: "{}" }),
        params(["settlements"]),
      );
    await post(key);
    await post("short");
    await post("has spaces and more than sixteen");
    await proxy.PUT(
      request("/api/bff/x", { method: "PUT", cookies, headers: { ...WRITE, "idempotency-key": key }, body: "{}" }),
      params(["x"]),
    );
    await proxyGet(request("/api/bff/x", { cookies, headers: { "idempotency-key": key } }), params(["x"]));
    const forwarded = api.requests.map((call) => [call.method, new Headers(call.init.headers).get("idempotency-key")]);
    expect(forwarded).toEqual([
      ["POST", key],
      ["POST", null],
      ["POST", null],
      ["PUT", null],
      ["GET", null],
    ]);
  });

  it("forwards no Idempotency-Key for a POST without one or with a character outside its form", async () => {
    const api = mockApi(() => json(201, {}));
    const cookies = { qrza_at: "a" };
    const post = (headers: Record<string, string>) =>
      proxyPost(
        request("/api/bff/settlements", { method: "POST", cookies, headers: { ...WRITE, ...headers }, body: "{}" }),
        params(["settlements"]),
      );
    await post({});
    await post({ "idempotency-key": "0b6f3c2e8d1a4f5b9c7e2a4d6f8b1c3%" });
    expect(api.requests.map((call) => [call.method, new Headers(call.init.headers).get("idempotency-key")])).toEqual([
      ["POST", null],
      ["POST", null],
    ]);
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
    const api = mockApi(() => json(201, { id: "w1" }));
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
    expect(api.requests).toHaveLength(1);
    expect(`${api.requests[0].method} ${api.requests[0].path}`).toBe("POST /api/v1/workspaces");
    expect(api.requests[0].init.body).toBe('{"name":"Flat 4"}');
  });

  it("refuses a body over 1 MiB without calling the API", async () => {
    const api = mockApi(() => json(201, {}));
    const response = await proxyPost(
      request("/api/bff/workspaces", {
        method: "POST",
        cookies: { qrza_at: "a" },
        headers: WRITE,
        body: JSON.stringify({ name: "x".repeat(1_048_576) }),
      }),
      params(["workspaces"]),
    );
    expect(response.status).toBe(413);
    expect(api).not.toHaveBeenCalled();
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
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await logout(
      request("/api/session/logout", { method: "POST", headers: WRITE, cookies: { qrza_at: "a", qrza_rt: "r" } }),
    );
    expect(response.status).toBe(204);
    expect(clearsBoth(response)).toBe(true);
    expect(api.requests).toHaveLength(1);
    expect(`${api.requests[0].method} ${api.requests[0].path}`).toBe("POST /api/v1/auth/logout");
    expect(authHeader(api.requests[0].init)).toBe("Bearer a");
  });

  it("clears cookies even when the API is down", async () => {
    mockApi(() => {
      throw new TypeError("fetch failed");
    });
    const response = await logout(
      request("/api/session/logout", { method: "POST", headers: WRITE, cookies: { qrza_at: "a" } }),
    );
    expect(response.status).toBe(204);
    expect(clearsBoth(response)).toBe(true);
  });
});
