import { describe, expect, it } from "vitest";

import { GET as callback } from "@/app/api/session/google/callback/route";
import { POST as finish } from "@/app/api/session/google/finish/route";
import { GET as start } from "@/app/api/session/google/route";

import { authHeader, json, mockApi, PAIR, request, WRITE } from "./helpers";

const STATE = "s".repeat(43);
const BINDING = "b".repeat(43);
const GOOGLE = `https://accounts.google.com/o/oauth2/v2/auth?client_id=web&state=${STATE}&nonce=n`;
const USER = { id: "u1", email: "a@b.pk", display_name: "Ayesha" };
const OAUTH_COOKIES = { qrza_oauth_state: STATE, qrza_oauth_binding: BINDING };

function authorize(location: string, binding: string | null = BINDING, status = 302): Response {
  const headers: Record<string, string> = { location };
  if (binding) headers["x-oauth-binding"] = binding;
  return new Response(null, { status, headers });
}

function cookies(response: Response): string[] {
  return response.headers.getSetCookie();
}

/** True when the three temporary cookies are cleared. */
function clearsOAuth(response: Response): boolean {
  const set = cookies(response);
  return ["state", "binding", "next"].every((name) =>
    set.some((c) => c.startsWith(`qrza_oauth_${name}=;`) && /Max-Age=0/.test(c)),
  );
}

function back(code = "the-code", state = STATE, saved: Record<string, string> = OAUTH_COOKIES) {
  return callback(
    request(`/api/session/google/callback?code=${code}&state=${state}`, {
      cookies: saved,
    }),
  );
}

describe("GET /api/session/google", () => {
  it("keeps the state and binding in short-lived httpOnly Lax cookies and sends the browser to Google", async () => {
    const api = mockApi(() => authorize(GOOGLE));
    const response = await start(request("/api/session/google"));
    expect(api.requests.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /api/v1/auth/oauth/google/authorize"]);
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(GOOGLE);
    expect(response.headers.get("location")).not.toContain(BINDING);
    expect(response.headers.get("cache-control")).toBe("no-store");
    const set = cookies(response);
    for (const [name, value] of Object.entries(OAUTH_COOKIES)) {
      const cookie = set.find((c) => c.startsWith(`${name}=`));
      expect(cookie).toContain(`${name}=${value}`);
      expect(cookie).toMatch(/HttpOnly/i);
      expect(cookie).toMatch(/SameSite=lax/i);
      expect(cookie).toMatch(/Max-Age=600/);
    }
  });

  it("keeps a safe ?next= in its own short-lived cookie, and drops an unsafe one", async () => {
    mockApi(() => authorize(GOOGLE));
    const kept = cookies(await start(request("/api/session/google?next=%2Finvite")));
    const next = kept.find((c) => c.startsWith("qrza_oauth_next="));
    expect(decodeURIComponent(next?.split(";")[0] ?? "")).toBe("qrza_oauth_next=/invite");
    expect(next).toMatch(/HttpOnly/i);
    expect(next).toMatch(/SameSite=lax/i);
    expect(next).toMatch(/Max-Age=600/);
    const dropped = cookies(await start(request("/api/session/google?next=%2F%2Fevil.example")));
    expect(decodeURIComponent(dropped.find((c) => c.startsWith("qrza_oauth_next="))?.split(";")[0] ?? "")).toBe(
      "qrza_oauth_next=/",
    );
  });

  it("goes back to sign-in with ?next= kept when it cannot start", async () => {
    mockApi(() => json(429, { code: "rate_limited" }));
    const response = await start(request("/api/session/google?next=%2Finvite"));
    expect(response.headers.get("location")).toBe("/sign-in?google=rate_limited&next=%2Finvite");
  });

  it.each([
    ["somewhere other than Google", authorize(`https://evil.example/auth?state=${STATE}`), "service_unavailable"],
    ["no binding", authorize(GOOGLE, null), "service_unavailable"],
    ["no state", authorize("https://accounts.google.com/o/oauth2/v2/auth"), "service_unavailable"],
    ["Google sign-in off at the API", json(404, { code: "oauth_provider_not_found" }), "unavailable"],
    ["a rate limit", json(429, { code: "rate_limited" }), "rate_limited"],
  ])("goes back to sign-in, setting nothing, for %s", async (_name, answer, outcome) => {
    mockApi(() => answer);
    const response = await start(request("/api/session/google"));
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(`/sign-in?google=${outcome}`);
    expect(cookies(response)).toEqual([]);
  });
});

describe("GET /api/session/google/callback", () => {
  it("signs in with the binding header, keeps the tokens pending and clears the state and binding", async () => {
    const api = mockApi((method, path) => {
      if (path.startsWith("/api/v1/auth/oauth/google/callback")) return json(201, { ...PAIR, user: USER });
      return json(401, { code: "unauthenticated" });
    });
    const response = await back();
    const call = api.requests[0];
    expect(`${call.method} ${call.path}`).toBe(`GET /api/v1/auth/oauth/google/callback?code=the-code&state=${STATE}`);
    expect(new Headers(call.init.headers).get("x-oauth-binding")).toBe(BINDING);
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/sign-in?google=signed_in");
    const set = cookies(response);
    // Not the session's yet: the sign-in page finishes it (below).
    expect(set.join("\n")).not.toMatch(/qrza_(at|rt)=/);
    const pending = set.find((c) => c.startsWith("qrza_oauth_pending="));
    expect(pending).toMatch(/HttpOnly/i);
    expect(pending).toMatch(/SameSite=lax/i);
    expect(pending).toMatch(/Max-Age=120/);
    expect(clearsOAuth(response)).toBe(true);
    expect(response.headers.get("location")).not.toContain("access-2");
  });

  it("sends the browser back with the ?next= it started with", async () => {
    mockApi(() => json(201, { ...PAIR, user: USER }));
    const response = await back("the-code", STATE, { ...OAUTH_COOKIES, qrza_oauth_next: "/invite" });
    expect(response.headers.get("location")).toBe("/sign-in?google=signed_in&next=%2Finvite");
    expect(clearsOAuth(response)).toBe(true);
  });

  it.each([
    ["a state other than this browser's", () => back("c", "x".repeat(43))],
    ["no state cookie", () => back("c", STATE, { qrza_oauth_binding: BINDING })],
    ["no binding cookie", () => back("c", STATE, { qrza_oauth_state: STATE })],
    [
      "no code",
      () =>
        callback(
          request(`/api/session/google/callback?state=${STATE}`, {
            cookies: OAUTH_COOKIES,
          }),
        ),
    ],
  ])("refuses %s without calling the API", async (_name, run) => {
    const api = mockApi(() => json(200, { ...PAIR, user: USER }));
    const response = await run();
    expect(api.requests).toEqual([]);
    expect(response.headers.get("location")).toBe("/sign-in?google=oauth_failed");
    expect(cookies(response).join("\n")).not.toContain("qrza_at=");
    expect(clearsOAuth(response)).toBe(true);
  });

  it("says so when the person cancelled at Google", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await callback(
      request(`/api/session/google/callback?error=access_denied&state=${STATE}`, { cookies: OAUTH_COOKIES }),
    );
    expect(api.requests).toEqual([]);
    expect(response.headers.get("location")).toBe("/sign-in?google=cancelled");
    expect(clearsOAuth(response)).toBe(true);
  });

  it.each([
    [409, "account_exists_link_required", "account_exists_link_required"],
    [403, "email_not_verified", "email_not_verified"],
    [401, "oauth_failed", "oauth_failed"],
    [503, "service_unavailable", "service_unavailable"],
    [500, "internal_error", "oauth_failed"],
  ])("passes the API's %i %s on to the sign-in page", async (status, code, outcome) => {
    mockApi(() => json(status, { code }));
    const response = await back();
    expect(response.headers.get("location")).toBe(`/sign-in?google=${outcome}`);
    expect(cookies(response).join("\n")).not.toContain("qrza_at=");
    expect(clearsOAuth(response)).toBe(true);
  });
});

/** The pending cookie a signed-in callback set, as name=value. */
function pendingCookie(response: Response): Record<string, string> {
  const cookie = cookies(response).find((c) => c.startsWith("qrza_oauth_pending="));
  const [name, value] = (cookie ?? "").split(";")[0].split("=");
  return { [name]: value };
}

describe("POST /api/session/google/finish", () => {
  it("ends the session already open here once Google's cross-site return is finished", async () => {
    const api = mockApi((method, path) => {
      if (path.startsWith("/api/v1/auth/oauth/google/callback")) return json(200, { ...PAIR, user: USER });
      if (path === "/api/v1/auth/logout") return new Response(null, { status: 204 });
      return json(404, {});
    });
    // Google's redirect is cross-site: the strict session cookies don't come with it.
    const returned = await back();
    expect(api.requests.some((c) => c.path === "/api/v1/auth/logout")).toBe(false);

    // The sign-in page's same-origin POST carries them, and the pending tokens.
    const response = await finish(
      request("/api/session/google/finish", {
        method: "POST",
        headers: WRITE,
        cookies: {
          qrza_at: "old-access",
          qrza_rt: "old-refresh",
          ...pendingCookie(returned),
        },
      }),
    );
    expect(response.status).toBe(204);
    const logout = api.requests.find((c) => c.path === "/api/v1/auth/logout");
    expect(logout && authHeader(logout.init)).toBe("Bearer old-access");
    const set = cookies(response).join("\n");
    expect(set).toContain("qrza_at=access-2");
    expect(set).toContain("qrza_rt=refresh-2");
    expect(set).toMatch(/qrza_oauth_pending=;.*Max-Age=0/);
    expect(await response.text()).toBe("");
  });

  it("refuses a cross-site finish", async () => {
    mockApi(() => json(200, {}));
    const response = await finish(
      request("/api/session/google/finish", {
        method: "POST",
        headers: { origin: "https://evil.example" },
      }),
    );
    expect(response.status).toBe(403);
  });

  it("refuses without pending tokens, setting no session", async () => {
    const api = mockApi(() => json(200, {}));
    const response = await finish(
      request("/api/session/google/finish", {
        method: "POST",
        headers: WRITE,
        cookies: { qrza_oauth_pending: "not-json" },
      }),
    );
    expect(response.status).toBe(401);
    expect(api.requests).toEqual([]);
    expect(cookies(response).join("\n")).not.toMatch(/qrza_(at|rt)=/);
  });
});
