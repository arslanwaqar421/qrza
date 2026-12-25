import { describe, expect, it } from "vitest";

import { GET as callback } from "@/app/api/session/google/callback/route";
import { DELETE as decline, GET as offer, POST as restore } from "@/app/api/session/restore/route";

import { json, mockApi, PAIR, request, WRITE } from "./helpers";

const TICKET = "t".repeat(43);
const STATE = "s".repeat(43);
const PATH = "/api/session/restore";
const USER = { id: "u1", email: "a@b.pk", display_name: "Ayesha" };
const COOKIE = "qrza_restore";

const inMinutes = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();

function post(body?: unknown, cookies?: Record<string, string>, headers: Record<string, string> = WRITE) {
  return restore(
    request(PATH, { method: "POST", headers, cookies, body: body === undefined ? undefined : JSON.stringify(body) }),
  );
}

function set(response: Response): string | undefined {
  return response.headers.getSetCookie().find((c) => c.startsWith(`${COOKIE}=`));
}

const cleared = (response: Response) => /^qrza_restore=;.*Max-Age=0/.test(set(response) ?? "");

/** Google's return for an account that is waiting to be deleted: its response and cookie. */
async function fromGoogle(refusal: Record<string, unknown>) {
  mockApi(() => json(409, refusal));
  const response = await callback(
    request(`/api/session/google/callback?code=c&state=${STATE}`, {
      cookies: { qrza_oauth_state: STATE, qrza_oauth_binding: "b".repeat(43) },
    }),
  );
  return { response, value: set(response)?.split(";")[0].slice(COOKIE.length + 1) ?? "" };
}

const DELETION = {
  code: "account_deletion_requested",
  cancellation_ticket: TICKET,
  cancellation_expires_at: inMinutes(10),
  deletion_at: "2027-01-24T10:00:00Z",
};

describe("/api/session/restore with a ticket from the page", () => {
  it.each([
    ["deactivated", "/api/v1/auth/reactivate"],
    ["deletion_requested", "/api/v1/auth/cancel-deletion"],
  ])("brings back an account that is %s and keeps the tokens in cookies", async (kind, path) => {
    const api = mockApi(() => json(200, { ...PAIR, user: USER }));
    const response = await post({ kind, ticket: TICKET });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ user: USER });
    expect(api.requests.map((c) => c.path)).toEqual([path]);
    expect(api.requests[0].init.body).toBe(JSON.stringify({ ticket: TICKET }));
    expect(response.headers.getSetCookie().join()).toContain("qrza_at=access-2");
  });

  it("refuses cross-site calls, large bodies and anything malformed without calling the API", async () => {
    const api = mockApi(() => json(200, {}));
    const away = { ...WRITE, origin: "https://evil.example" };
    expect((await post({ kind: "deactivated", ticket: TICKET }, undefined, away)).status).toBe(403);
    expect((await decline(request(PATH, { method: "DELETE", headers: away }))).status).toBe(403);
    expect((await post({ kind: "deactivated", ticket: "t".repeat(5000) })).status).toBe(413);
    for (const body of [{ kind: "toString", ticket: TICKET }, { kind: "deactivated", ticket: "short" }, [], {}]) {
      expect((await post(body)).status).toBe(422);
    }
    expect((await post()).status).toBe(410);
    expect(api.requests).toEqual([]);
  });
});

describe("/api/session/restore after Google", () => {
  it("keeps the ticket in a short strict cookie, never in the address", async () => {
    const { response } = await fromGoogle(DELETION);
    expect(response.headers.get("location")).toBe("/sign-in?google=account_closed");
    const cookie = set(response);
    expect(cookie).toMatch(/HttpOnly/i);
    expect(cookie).toMatch(/SameSite=strict/i);
    const age = Number(/Max-Age=(\d+)/.exec(cookie ?? "")?.[1]);
    expect(age).toBeGreaterThan(500);
    expect(age).toBeLessThanOrEqual(600);
    expect(response.headers.getSetCookie().join()).not.toMatch(/qrza_(at|rt)=/);
  });

  it("tells the page what it is, without the ticket", async () => {
    const { value } = await fromGoogle(DELETION);
    const answer = await offer(request(PATH, { cookies: { [COOKIE]: value } }));
    expect(await answer.json()).toEqual({ kind: "deletion_requested", deletion_at: DELETION.deletion_at });
    expect((await offer(request(PATH))).status).toBe(404);
    expect((await offer(request(PATH, { cookies: { [COOKIE]: "garbage" } }))).status).toBe(404);
  });

  it.each([
    [200, { ...PAIR, user: USER }, true],
    [410, { code: "token_invalid" }, true],
    [503, { code: "service_unavailable" }, false],
  ])("spends it once: after a %i the cookie is cleared is %s", async (status, body, clears) => {
    const { value } = await fromGoogle({
      code: "account_deactivated",
      reactivation_ticket: TICKET,
      reactivation_expires_at: inMinutes(10),
    });
    const api = mockApi(() => json(status, body));
    const response = await post(undefined, { [COOKIE]: value });
    expect(response.status).toBe(status);
    expect(api.requests[0].path).toBe("/api/v1/auth/reactivate");
    expect(cleared(response)).toBe(clears);
  });

  it("forgets it on Not now", async () => {
    const response = await decline(request(PATH, { method: "DELETE", headers: WRITE }));
    expect(response.status).toBe(204);
    expect(cleared(response)).toBe(true);
  });
});
