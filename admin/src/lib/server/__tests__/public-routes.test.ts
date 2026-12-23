import { beforeEach, describe, expect, it } from "vitest";

import { POST as publicAction } from "@/app/api/public/[action]/route";
import { POST as register } from "@/app/api/session/register/route";
import { POST as resend } from "@/app/api/session/resend-verification/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const TOKEN = "a".repeat(43);

function call(action: string, body: unknown, headers: Record<string, string> = WRITE, cookies?: Record<string, string>) {
  return publicAction(
    request(`/api/public/${action}`, { method: "POST", headers, body: JSON.stringify(body), cookies }),
    { params: Promise.resolve({ action }) },
  );
}

beforeEach(() => resetRefreshState());

describe("POST /api/public/[action]", () => {
  it.each([
    ["verify-email", { token: TOKEN }, "/api/v1/auth/email/verify"],
    ["forgot-password", { email: "a@b.pk" }, "/api/v1/auth/password/forgot"],
    ["reset-password", { token: TOKEN, new_password: "long enough pw" }, "/api/v1/auth/password/reset"],
    ["group-invitation-preview", { token: TOKEN }, "/api/v1/group-invitations/preview"],
    ["invitation-preview", { token: TOKEN }, "/api/v1/invitations/preview"],
  ])("forwards %s with the token in the body only, with no session", async (action, body, path) => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call(action, body, WRITE, { __Host_x: "y", qrza_at: "access-1" });
    expect(response.status).toBe(204);
    expect(api.requests).toHaveLength(1);
    const [sent] = api.requests;
    expect(sent.method).toBe("POST");
    expect(sent.path).toBe(path);
    expect(sent.path).not.toContain("?");
    expect(JSON.parse(String(sent.init.body))).toEqual(body);
    expect(authHeader(sent.init)).toBeNull();
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("passes only the listed fields on", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    await call("verify-email", { token: TOKEN, user_id: "someone-else" });
    expect(JSON.parse(String(api.requests[0].init.body))).toEqual({ token: TOKEN });
  });

  it("refuses an action it does not know", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call("login", { token: TOKEN });
    expect(response.status).toBe(404);
    const proto = await call("__proto__", { token: TOKEN });
    expect(proto.status).toBe(404);
    expect(api.requests).toHaveLength(0);
  });

  it("refuses a cross-site call", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call("verify-email", { token: TOKEN }, { "content-type": "application/json" });
    expect(response.status).toBe(403);
    expect(api.requests).toHaveLength(0);
  });

  it.each([[{}], [{ token: 7 }], [[TOKEN]], ["token"]])("answers 422 for a body like %j", async (body) => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await call("verify-email", body);
    expect(response.status).toBe(422);
    expect(api.requests).toHaveLength(0);
  });

  it("answers 415 for a body that is not JSON", async () => {
    mockApi(() => new Response(null, { status: 204 }));
    const response = await call("verify-email", { token: TOKEN }, { ...WRITE, "content-type": "text/plain" });
    expect(response.status).toBe(415);
  });

  it("passes the API's refusal through", async () => {
    mockApi(() => json(410, { code: "token_invalid" }, { "content-type": "application/problem+json" }));
    const response = await call("verify-email", { token: TOKEN });
    expect(response.status).toBe(410);
    expect((await response.json()).code).toBe("token_invalid");
  });

  it("clears this browser's session cookies after a password reset", async () => {
    mockApi(() => new Response(null, { status: 204 }));
    const response = await call("reset-password", { token: TOKEN, new_password: "long enough pw" });
    expect(response.status).toBe(204);
    const cookies = response.headers.getSetCookie();
    expect(cookies.some((c) => /^qrza_at=;/.test(c))).toBe(true);
    expect(cookies.some((c) => /^qrza_rt=;/.test(c))).toBe(true);
  });

  it("keeps the cookies when a reset is refused", async () => {
    mockApi(() => json(410, { code: "token_invalid" }, { "content-type": "application/problem+json" }));
    const response = await call("reset-password", { token: TOKEN, new_password: "long enough pw" });
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("answers 502 when the API is unreachable", async () => {
    mockApi(() => {
      throw new TypeError("fetch failed");
    });
    const response = await call("forgot-password", { email: "a@b.pk" });
    expect(response.status).toBe(502);
  });
});

describe("POST /api/session/register", () => {
  const body = { email: "a@b.pk", password: "long enough pw", display_name: "Ayesha" };

  it("creates the account, stores tokens in cookies and returns only the user", async () => {
    const api = mockApi((method, path) =>
      path === "/api/v1/auth/register"
        ? json(201, { ...PAIR, user: { id: "u1", display_name: "Ayesha" } })
        : new Response(null, { status: 204 }),
    );
    const response = await register(
      request("/api/session/register", { method: "POST", headers: WRITE, body: JSON.stringify(body) }),
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ user: { id: "u1", display_name: "Ayesha" } });
    expect(JSON.parse(String(api.requests[0].init.body))).toEqual(body);
    expect(response.headers.getSetCookie().join("\n")).toContain("qrza_at=access-2");
  });

  it("passes a refusal through without cookies", async () => {
    mockApi(() => json(409, { code: "email_unavailable" }, { "content-type": "application/problem+json" }));
    const response = await register(
      request("/api/session/register", { method: "POST", headers: WRITE, body: JSON.stringify(body) }),
    );
    expect(response.status).toBe(409);
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it("refuses a cross-site sign-up", async () => {
    const api = mockApi(() => json(201, { ...PAIR, user: {} }));
    const response = await register(
      request("/api/session/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      }),
    );
    expect(response.status).toBe(403);
    expect(api.requests).toHaveLength(0);
  });

  it("answers 422 when a field is missing", async () => {
    mockApi(() => json(201, { ...PAIR, user: {} }));
    const response = await register(
      request("/api/session/register", {
        method: "POST",
        headers: WRITE,
        body: JSON.stringify({ email: "a@b.pk", password: "x" }),
      }),
    );
    expect(response.status).toBe(422);
  });
});

describe("POST /api/session/resend-verification", () => {
  it("asks the API as the signed-in user", async () => {
    const api = mockApi(() => new Response(null, { status: 202 }));
    const response = await resend(
      request("/api/session/resend-verification", { method: "POST", headers: WRITE, cookies: { qrza_at: "access-1" } }),
    );
    expect(response.status).toBe(202);
    expect(api.requests[0].path).toBe("/api/v1/auth/email/resend-verification");
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
  });

  it("answers 401 with no session", async () => {
    const api = mockApi(() => new Response(null, { status: 202 }));
    const response = await resend(request("/api/session/resend-verification", { method: "POST", headers: WRITE }));
    expect(response.status).toBe(401);
    expect(api.requests).toHaveLength(0);
  });

  it("refuses a cross-site call", async () => {
    const api = mockApi(() => new Response(null, { status: 202 }));
    const response = await resend(
      request("/api/session/resend-verification", { method: "POST", cookies: { qrza_at: "access-1" } }),
    );
    expect(response.status).toBe(403);
    expect(api.requests).toHaveLength(0);
  });
});
