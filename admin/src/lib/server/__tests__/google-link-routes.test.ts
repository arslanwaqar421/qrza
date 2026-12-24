import { beforeEach, describe, expect, it } from "vitest";

import { GET as callback } from "@/app/api/session/google/callback/route";
import { POST as finish } from "@/app/api/session/google/link/finish/route";
import { POST as start } from "@/app/api/session/google/link/route";
import { GET as identities } from "@/app/api/session/identities/route";
import { DELETE as unlink } from "@/app/api/session/identities/google/route";

import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, request, WRITE } from "./helpers";

const STATE = "l".repeat(43);
const BINDING = "k".repeat(43);
const SIGN_IN_STATE = "s".repeat(43);
const GOOGLE = `https://accounts.google.com/o/oauth2/v2/auth?client_id=web&state=${STATE}&nonce=n`;
const SESSION = { qrza_at: "access-1", qrza_rt: "refresh-1" };
const LINK_COOKIES = { qrza_link_state: STATE, qrza_link_binding: BINDING };

beforeEach(() => resetRefreshState());

function authorized(url = GOOGLE, binding: string | null = BINDING): Response {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (binding) headers["x-oauth-binding"] = binding;
  return new Response(JSON.stringify({ authorization_url: url }), { status: 200, headers });
}

function cookies(response: Response): string[] {
  return response.headers.getSetCookie();
}

function clearsLink(response: Response): boolean {
  return ["state", "binding", "code"].every((name) =>
    cookies(response).some((c) => c.startsWith(`qrza_link_${name}=;`) && /Max-Age=0/.test(c)),
  );
}

function startLink(headers: Record<string, string> = WRITE) {
  return start(request("/api/session/google/link", { method: "POST", headers, cookies: SESSION }));
}

function finishLink(saved: Record<string, string> = { ...LINK_COOKIES, qrza_link_code: "the-code" }) {
  return finish(
    request("/api/session/google/link/finish", {
      method: "POST",
      headers: WRITE,
      cookies: { ...SESSION, ...saved },
    }),
  );
}

describe("POST /api/session/google/link", () => {
  it("keeps the state and binding in httpOnly Lax cookies and answers only the URL", async () => {
    const api = mockApi(() => authorized());
    const response = await startLink();
    expect(api.requests.map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /api/v1/auth/identities/google/authorize",
    ]);
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
    expect(response.status).toBe(200);
    const text = await response.text();
    expect(JSON.parse(text)).toEqual({ url: GOOGLE });
    expect(text).not.toContain(BINDING);
    expect(response.headers.get("cache-control")).toBe("no-store");
    for (const [name, value] of [
      ["qrza_link_state", STATE],
      ["qrza_link_binding", BINDING],
    ]) {
      const cookie = cookies(response).find((c) => c.startsWith(`${name}=`));
      expect(cookie).toContain(`${name}=${value}`);
      expect(cookie).toMatch(/HttpOnly/i);
      expect(cookie).toMatch(/SameSite=lax/i);
      expect(cookie).toMatch(/Max-Age=600/);
    }
    expect(cookies(response).join("\n")).not.toContain("qrza_oauth_");
  });

  it.each([
    ["somewhere other than Google", authorized(`https://evil.example/auth?state=${STATE}`)],
    ["no binding", authorized(GOOGLE, null)],
    ["no state", authorized("https://accounts.google.com/o/oauth2/v2/auth")],
  ])("refuses %s and sets nothing", async (_name, answer) => {
    mockApi(() => answer);
    const response = await startLink();
    expect(response.status).toBe(502);
    expect(cookies(response)).toEqual([]);
  });

  it("passes the API's reauthentication_required through", async () => {
    mockApi(() => json(403, { code: "reauthentication_required" }));
    const response = await startLink();
    expect(response.status).toBe(403);
    expect((await response.json()).code).toBe("reauthentication_required");
    expect(cookies(response)).toEqual([]);
  });

  it("refuses a write without the CSRF header", async () => {
    const api = mockApi(() => authorized());
    const response = await startLink({ origin: WRITE.origin });
    expect(response.status).toBe(403);
    expect(api.requests).toEqual([]);
  });
});

describe("GET /api/session/google/callback for a link", () => {
  function back(query: string, saved: Record<string, string> = LINK_COOKIES) {
    return callback(request(`/api/session/google/callback?${query}`, { cookies: saved }));
  }

  it("keeps the code in a short-lived cookie and redirects, without calling the API", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await back(`code=the-code&state=${STATE}`);
    expect(api.requests).toEqual([]);
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/account?google=link");
    const code = cookies(response).find((c) => c.startsWith("qrza_link_code="));
    expect(code).toContain("qrza_link_code=the-code");
    expect(code).toMatch(/HttpOnly/i);
    expect(code).toMatch(/SameSite=lax/i);
    expect(code).toMatch(/Max-Age=120/);
    // The state and binding stay for the finish.
    expect(cookies(response).join("\n")).not.toMatch(/qrza_link_(state|binding)=;/);
  });

  it("says so when the person cancelled at Google, and clears the cookies", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await back(`error=access_denied&state=${STATE}`);
    expect(api.requests).toEqual([]);
    expect(response.headers.get("location")).toBe("/account?google=cancelled");
    expect(clearsLink(response)).toBe(true);
  });

  it("refuses a state that matches no cookie, as a sign-in", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await back(`code=c&state=${"x".repeat(43)}`);
    expect(api.requests).toEqual([]);
    expect(response.headers.get("location")).toBe("/sign-in?google=oauth_failed");
    expect(cookies(response).join("\n")).not.toContain("qrza_link_code=the");
  });

  it("leaves a sign-in's state alone when both flows have cookies", async () => {
    mockApi(() => json(401, { code: "oauth_failed" }));
    const response = await back(`code=c&state=${SIGN_IN_STATE}`, {
      ...LINK_COOKIES,
      qrza_oauth_state: SIGN_IN_STATE,
      qrza_oauth_binding: BINDING,
    });
    expect(response.headers.get("location")).toBe("/sign-in?google=oauth_failed");
  });
});

describe("POST /api/session/google/link/finish", () => {
  it("sends the code, state and binding from the cookies and clears them", async () => {
    const api = mockApi(() => json(201, { provider: "google", provider_email: "a@b.pk", linked_at: "2026-12-24T00:00:00Z" }));
    const response = await finishLink();
    expect(api.requests).toHaveLength(1);
    const call = api.requests[0];
    expect(`${call.method} ${call.path}`).toBe("POST /api/v1/auth/identities/google/finish");
    expect(authHeader(call.init)).toBe("Bearer access-1");
    expect(new Headers(call.init.headers).get("x-oauth-binding")).toBe(BINDING);
    expect(JSON.parse(String(call.init.body))).toEqual({ code: "the-code", state: STATE });
    expect(response.status).toBe(201);
    expect(JSON.stringify(await response.json())).not.toContain(BINDING);
    expect(clearsLink(response)).toBe(true);
  });

  it("clears the cookies when the API refuses", async () => {
    mockApi(() => json(409, { code: "identity_already_linked" }));
    const response = await finishLink();
    expect(response.status).toBe(409);
    expect((await response.json()).code).toBe("identity_already_linked");
    expect(clearsLink(response)).toBe(true);
  });

  it.each([
    ["no code", { ...LINK_COOKIES }],
    ["no state", { qrza_link_binding: BINDING, qrza_link_code: "c" }],
    ["no binding", { qrza_link_state: STATE, qrza_link_code: "c" }],
  ])("answers 400 oauth_failed without calling the API for %s", async (_name, saved) => {
    const api = mockApi(() => json(201, {}));
    const response = await finishLink(saved);
    expect(api.requests).toEqual([]);
    expect(response.status).toBe(400);
    expect((await response.json()).code).toBe("oauth_failed");
    expect(clearsLink(response)).toBe(true);
  });

  it("refuses a write without the CSRF header", async () => {
    const api = mockApi(() => json(201, {}));
    const response = await finish(
      request("/api/session/google/link/finish", {
        method: "POST",
        headers: { origin: WRITE.origin },
        cookies: { ...SESSION, ...LINK_COOKIES, qrza_link_code: "c" },
      }),
    );
    expect(response.status).toBe(403);
    expect(api.requests).toEqual([]);
  });
});

describe("GET /api/session/identities", () => {
  const METHODS = { items: [], has_password: true };

  it("relays the sign-in methods and adds google_available", async () => {
    mockApi(() => json(200, METHODS));
    process.env.QRZA_ADMIN_GOOGLE_SIGN_IN = "true";
    try {
      const response = await identities(request("/api/session/identities", { cookies: SESSION }));
      expect(await response.json()).toEqual({ ...METHODS, google_available: true });
      expect(response.headers.get("cache-control")).toBe("no-store");
    } finally {
      delete process.env.QRZA_ADMIN_GOOGLE_SIGN_IN;
    }
    mockApi(() => json(200, METHODS));
    const off = await identities(request("/api/session/identities", { cookies: SESSION }));
    expect((await off.json()).google_available).toBe(false);
  });

  it("answers 401 and clears the session when it is gone", async () => {
    mockApi(() => json(401, { code: "unauthenticated" }));
    const response = await identities(request("/api/session/identities", { cookies: { qrza_at: "a" } }));
    expect(response.status).toBe(401);
  });
});

describe("DELETE /api/session/identities/google", () => {
  function remove(headers: Record<string, string> = WRITE) {
    return unlink(request("/api/session/identities/google", { method: "DELETE", headers, cookies: SESSION }));
  }

  it("relays the unlink", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await remove();
    expect(response.status).toBe(204);
    expect(`${api.requests[0].method} ${api.requests[0].path}`).toBe("DELETE /api/v1/auth/identities/google");
  });

  it("passes last_sign_in_method through", async () => {
    mockApi(() => json(409, { code: "last_sign_in_method" }));
    const response = await remove();
    expect(response.status).toBe(409);
    expect((await response.json()).code).toBe("last_sign_in_method");
  });

  it("refuses a write without the CSRF header", async () => {
    const api = mockApi(() => new Response(null, { status: 204 }));
    const response = await remove({ origin: WRITE.origin });
    expect(response.status).toBe(403);
    expect(api.requests).toEqual([]);
  });
});
