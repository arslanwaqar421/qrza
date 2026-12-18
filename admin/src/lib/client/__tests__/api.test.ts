import { describe, expect, it, vi } from "vitest";

import { api, ApiError, currentUser, describeError, safeNextPath, setSignedOutHandler, signOut } from "../api";

function respond(status: number, body?: unknown) {
  const fetchMock = vi.fn(async () =>
    body === undefined ? new Response(null, { status }) : Response.json(body, { status }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("api", () => {
  it("calls the proxy with the CSRF header and a JSON body", async () => {
    const fetchMock = respond(201, { id: "w1" });
    expect(await api("/workspaces", { method: "POST", body: { name: "Flat" } })).toEqual({ id: "w1" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/bff/workspaces");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
    expect(new Headers(init.headers).get("x-qrza-csrf")).toBe("1");
    expect(init.body).toBe('{"name":"Flat"}');
  });

  it("returns nothing for 204", async () => {
    respond(204);
    expect(await api("/x", { method: "DELETE" })).toBeUndefined();
  });

  it("throws the problem's code and field errors", async () => {
    respond(422, { code: "validation_failed", errors: [{ pointer: "/name", message: "required" }, { bad: 1 }] });
    const error = await api("/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("validation_failed");
    expect((error as ApiError).fieldErrors).toEqual([{ pointer: "/name", message: "required" }]);
  });

  it("reports a lost session to the handler", async () => {
    respond(401, { code: "unauthenticated" });
    const handler = vi.fn();
    setSignedOutHandler(handler);
    await expect(api("/me")).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledOnce();
    setSignedOutHandler(() => {});
  });
});

describe("currentUser", () => {
  it("is null without a session", async () => {
    respond(401, { code: "unauthenticated" });
    expect(await currentUser()).toBeNull();
  });
});

describe("signOut", () => {
  it("resolves when the session ended", async () => {
    respond(204);
    await expect(signOut()).resolves.toBeUndefined();
  });

  it("throws when the admin server refused", async () => {
    respond(403, { code: "forbidden" });
    await expect(signOut()).rejects.toBeInstanceOf(ApiError);
  });
});

describe("safeNextPath", () => {
  it.each([
    ["/workspaces/1", "/workspaces/1"],
    [null, "/"],
    ["https://evil.test", "/"],
    ["//evil.test", "/"],
    ["/\\evil.test", "/"],
    ["javascript:alert(1)", "/"],
    ["/a\nb", "/"],
  ])("%j -> %j", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});

describe("describeError", () => {
  it("uses plain words for known codes and a fallback otherwise", () => {
    expect(describeError(new ApiError(401, "invalid_credentials"))).toMatch(/incorrect/);
    expect(describeError(new ApiError(409, "group_has_debts", "Settle debts first."))).toBe("Settle debts first.");
    expect(describeError(new Error("boom"))).toBe("Something went wrong. Try again.");
  });
});
