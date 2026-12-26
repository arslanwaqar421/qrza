import { ApiError, NetworkError, SignedOutError } from "../src/api/errors";
import { REFRESH_TIMEOUT_MS, type RequestOptions } from "../src/api/http";
import { Session } from "../src/auth/session";
import type { TokenStore } from "../src/auth/tokenStore";
import { clearExports } from "../src/exports/exportFile";

const mockExports = { deleted: 0, fail: false };
jest.mock("expo-file-system", () => {
  class Directory {
    get exists() {
      return true;
    }
    delete() {
      if (mockExports.fail) throw new Error("disk");
      mockExports.deleted += 1;
    }
  }
  return { Directory, File: class {}, Paths: { cache: {} } };
});
jest.mock("expo-sharing", () => ({}));

type Call = { path: string; options: RequestOptions };

const user = {
  id: "u1",
  email: "a@example.com",
  display_name: "Ayesha",
  email_verified_at: null,
  avatar_id: null,
  last_active_workspace_id: null,
};

const profile = {
  ...user,
  phone_e164: null,
  locale: "en" as const,
  onboarding_completed_at: null,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
};

function tokens(n: number) {
  return {
    token_type: "Bearer" as const,
    access_token: `access-${n}`,
    expires_in: 900,
    refresh_token: `refresh-${n}`,
    refresh_expires_at: "2027-01-17T00:00:00Z",
  };
}

function memoryStore(initial: string | null = null): TokenStore & { value: string | null } {
  const store = {
    value: initial,
    readRefreshToken: async () => store.value,
    writeRefreshToken: async (token: string) => {
      store.value = token;
    },
    clear: async () => {
      store.value = null;
    },
  };
  return store;
}

function setup(
  handler: (call: Call) => unknown | Promise<unknown>,
  { saved = null as string | null, start = 1_000_000 } = {},
) {
  const calls: Call[] = [];
  let clock = start;
  const store = memoryStore(saved);
  const request = jest.fn(async (path: string, options: RequestOptions = {}) => {
    const call = { path, options };
    calls.push(call);
    return handler(call);
  }) as unknown as <T>(path: string, options?: RequestOptions) => Promise<T>;
  const session = new Session({ request, store, now: () => clock });
  return {
    session,
    store,
    calls,
    advance: (ms: number) => {
      clock += ms;
    },
  };
}

const unauthenticated = () => new ApiError(401, "unauthenticated", null);

function gate() {
  let release: () => void = () => {};
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

describe("Session", () => {
  it("is signed out at start when nothing is saved", async () => {
    const { session, calls } = setup(() => null);
    await session.restore();
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(calls).toHaveLength(0);
  });

  it("signs in, keeps the refresh token in the store and the access token in memory", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "correct horse");
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("signs in with Google: a nonce first, then the ID token with it", async () => {
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/oauth/nonce") return { nonce: "n".repeat(43), expires_at: "x" };
      if (path === "/auth/oauth/google") return { ...tokens(1), user };
      throw new Error(`unexpected ${path}`);
    });
    const nonce = await session.oauthNonce();
    await session.signInWithGoogle("id.token.jwt", nonce);
    expect(calls.map((c) => [c.path, c.options.method, c.options.body])).toEqual([
      ["/auth/oauth/nonce", "POST", undefined],
      ["/auth/oauth/google", "POST", { id_token: "id.token.jwt", nonce: "n".repeat(43) }],
    ]);
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("refuses a nonce answer without a nonce", async () => {
    const { session } = setup(() => ({}));
    await expect(session.oauthNonce()).rejects.toMatchObject({ code: "bad_response" });
  });

  it("sends the access token on authorized requests", async () => {
    const { session, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return { ok: true };
    });
    await session.signIn("a@example.com", "pw");
    await session.authorized("/me");
    expect(calls[1].options.accessToken).toBe("access-1");
  });

  it("restores a saved session by refreshing, then reading /me", async () => {
    const { session, store, calls } = setup(
      ({ path }) => {
        if (path === "/auth/refresh") return tokens(2);
        if (path === "/me") return profile;
        throw new Error(path);
      },
      { saved: "refresh-1" },
    );
    await session.restore();
    expect(session.getState()).toEqual({ status: "signedIn", user: { ...user, onboarding_completed_at: null } });
    expect(calls[0].options.body).toEqual({ refresh_token: "refresh-1" });
    expect(calls[1].options.accessToken).toBe("access-2");
    expect(store.value).toBe("refresh-2");
  });

  it("signs out and clears the store when the saved refresh token is refused", async () => {
    const { session, store } = setup(
      () => {
        throw new ApiError(401, "invalid_refresh_token", null);
      },
      { saved: "refresh-1" },
    );
    await session.restore();
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("stays signed in-able when offline at start, and keeps the saved token", async () => {
    const { session, store } = setup(
      () => {
        throw new NetworkError();
      },
      { saved: "refresh-1" },
    );
    await session.restore();
    expect(session.getState()).toEqual({ status: "unreachable" });
    expect(store.value).toBe("refresh-1");
  });

  it("refreshes before the access token expires", async () => {
    const { session, calls, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      return {};
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000 - 30_000); // inside the expiry margin
    await session.authorized("/me");
    expect(calls.map((c) => c.path)).toEqual(["/auth/login", "/auth/refresh", "/me"]);
    expect(calls[2].options.accessToken).toBe("access-2");
  });

  it("shares one refresh between concurrent requests, so a refresh token is never reused", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { session, calls, advance } = setup(async ({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") {
        await gate;
        return tokens(2);
      }
      return {};
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    const all = Promise.all([
      session.authorized("/a"),
      session.authorized("/b"),
      session.authorized("/c"),
    ]);
    release();
    await all;
    expect(calls.filter((c) => c.path === "/auth/refresh")).toHaveLength(1);
  });

  it("retries a 401 once after refreshing", async () => {
    let meCalls = 0;
    const { session, calls } = setup(({ path, options }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      meCalls += 1;
      if (options.accessToken === "access-1") throw unauthenticated();
      return { ok: true };
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.authorized("/me")).resolves.toEqual({ ok: true });
    expect(meCalls).toBe(2);
    expect(calls.map((c) => c.path)).toEqual(["/auth/login", "/me", "/auth/refresh", "/me"]);
  });

  it("signs out when the refresh token is refused during a request", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") throw new ApiError(401, "invalid_refresh_token", null);
      throw unauthenticated();
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.authorized("/me")).rejects.toBeInstanceOf(SignedOutError);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("keeps the session when a refresh fails for lack of network", async () => {
    const { session, store, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new NetworkError();
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await expect(session.authorized("/me")).rejects.toBeInstanceOf(NetworkError);
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("does not pass other API errors through as sign-outs", async () => {
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new ApiError(403, "forbidden", null);
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.authorized("/x")).rejects.toMatchObject({ code: "forbidden" });
    expect(session.getState().status).toBe("signedIn");
  });

  it("signs out locally even when the API cannot be reached", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new NetworkError();
    });
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("runs sign-out tasks with a live token before telling the API", async () => {
    const order: string[] = [];
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      order.push(path);
      return undefined;
    });
    session.onSignOut(() => {
      order.push(`start:${session.getState().status}`);
      return async (token) => {
        order.push(`task:${token}`);
      };
    });
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    await session.lastRevoke;
    // Started while the sign-in was still in place, finished with its token.
    expect(order).toEqual(["start:signedIn", "task:access-1", "/auth/logout"]);
  });

  it("runs sign-out tasks without a token offline, and ignores their failures", async () => {
    const { session, advance, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new NetworkError();
    });
    const tokensSeen: (string | null)[] = [];
    session.onSignOut(() => async (token) => {
      tokensSeen.push(token);
      throw new Error("boom");
    });
    session.onSignOut(() => {
      throw new Error("boom at the start");
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await session.signOut();
    await session.lastRevoke;
    expect(tokensSeen).toEqual([null]);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("runs sign-out tasks without a token after signing out everywhere, and stops when removed", async () => {
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return undefined;
    });
    const finish = jest.fn(async () => {});
    const task = jest.fn(() => finish);
    const stop = session.onSignOut(task);
    await session.signIn("a@example.com", "pw");
    await session.signOutEverywhere();
    expect(finish).toHaveBeenCalledWith(null, expect.anything());
    stop();
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    await session.lastRevoke;
    expect(task).toHaveBeenCalledTimes(1);
  });

  it("tells a late sign-out task when a newer sign-in started meanwhile", async () => {
    let releaseRefresh: () => void = () => {};
    const { session, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") {
        return new Promise((resolve) => {
          releaseRefresh = () => resolve(tokens(2));
        });
      }
      return undefined;
    });
    const seen: { token: string | null; superseded: boolean }[] = [];
    session.onSignOut(() => async (token, ended) => {
      seen.push({ token, superseded: ended.superseded() });
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await session.signOut();
    // The logout's refresh is still out when the person signs in again.
    await session.signIn("a@example.com", "pw");
    releaseRefresh();
    await session.lastRevoke;
    expect(seen).toEqual([{ token: "access-2", superseded: true }]);
    expect(session.getState().status).toBe("signedIn");
  });

  it("empties the exports folder on sign-out, and still signs out if that fails", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return undefined;
    });
    // The same task the app registers, on this test's session.
    session.onSignOut(() => {
      clearExports();
    });
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    await session.lastRevoke;
    expect(mockExports.deleted).toBe(1);

    mockExports.fail = true;
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    await session.lastRevoke;
    expect(mockExports.deleted).toBe(1);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("signs out everywhere only after the API confirms", async () => {
    let statusDuringCall: string | undefined;
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/logout-all") {
        statusDuringCall = session.getState().status;
        return undefined;
      }
      throw new Error(path);
    });
    await session.signIn("a@example.com", "pw");
    await session.signOutEverywhere();
    expect(calls[1]).toEqual({
      path: "/auth/logout-all",
      options: { method: "POST", accessToken: "access-1" },
    });
    expect(statusDuringCall).toBe("signedIn");
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("refreshes first to sign out everywhere when the access token expired", async () => {
    const { session, calls, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      return undefined;
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await session.signOutEverywhere();
    expect(calls.map((call) => call.path)).toEqual(["/auth/login", "/auth/refresh", "/auth/logout-all"]);
    expect(calls[2].options.accessToken).toBe("access-2");
    expect(session.getState()).toEqual({ status: "signedOut" });
  });

  it("keeps the session and throws when signing out everywhere fails offline", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new NetworkError();
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.signOutEverywhere()).rejects.toBeInstanceOf(NetworkError);
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("ends the session only once the API accepts the deactivation", async () => {
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return undefined;
    });
    await session.signIn("a@example.com", "pw");
    await session.deactivate();
    expect(calls[1]).toEqual({
      path: "/me/deactivate",
      options: { method: "POST", accessToken: "access-1" },
    });
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("keeps the session when deactivation is refused for open balances", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new ApiError(409, "open_balances", null);
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.deactivate()).rejects.toMatchObject({ code: "open_balances" });
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("ends the session once a deletion is accepted, with no logout call, and says when", async () => {
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return { deletion_at: "2027-01-24T10:00:00Z" };
    });
    const ended = jest.fn();
    session.onSignOut(ended);
    await session.signIn("a@example.com", "pw");
    await expect(session.requestDeletion()).resolves.toBe("2027-01-24T10:00:00Z");
    expect(calls.map((call) => call.path)).toEqual(["/auth/login", "/me/deletion-request"]);
    expect(ended).toHaveBeenCalledTimes(1);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("keeps the session when a deletion is refused", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new ApiError(409, "last_owner", null);
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.requestDeletion()).rejects.toMatchObject({ code: "last_owner" });
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("signs in with a cancellation ticket", async () => {
    const { session, store, calls } = setup(() => ({ ...tokens(1), user }));
    await session.cancelDeletion("ticket-456");
    expect(calls[0]).toEqual({
      path: "/auth/cancel-deletion",
      options: { method: "POST", body: { ticket: "ticket-456" } },
    });
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("signs in with a reactivation ticket", async () => {
    const { session, store, calls } = setup(() => ({ ...tokens(1), user }));
    await session.reactivate("ticket-123");
    expect(calls[0]).toEqual({
      path: "/auth/reactivate",
      options: { method: "POST", body: { ticket: "ticket-123" } },
    });
    expect(session.getState()).toEqual({ status: "signedIn", user });
    expect(store.value).toBe("refresh-1");
  });

  it("does not let a refresh that finishes after sign-out bring the session back", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { session, store, advance } = setup(async ({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") {
        await gate;
        return tokens(2);
      }
      return {};
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    const pending = session.authorized("/me");
    await session.signOut();
    release();
    await expect(pending).rejects.toBeInstanceOf(SignedOutError);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("clears an older token from the store if the new one cannot be saved", async () => {
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new Error(path);
    });
    store.value = "stale";
    store.writeRefreshToken = async () => {
      throw new Error("keystore unavailable");
    };
    await session.signIn("a@example.com", "pw");
    expect(store.value).toBeNull();
    expect(session.getState().status).toBe("signedIn");
  });

  it("notifies subscribers when the state changes", async () => {
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return undefined;
    });
    const listener = jest.fn();
    const unsubscribe = session.subscribe(listener);
    await session.signIn("a@example.com", "pw");
    unsubscribe();
    await session.signOut();
    expect(listener).toHaveBeenCalledTimes(1);
  });
  it.each([
    [429, "rate_limited"],
    [503, "service_unavailable"],
    [502, "http_502"],
  ])("stays unreachable and keeps the saved token when restore gets %i", async (status, code) => {
    const { session, store } = setup(
      () => {
        throw new ApiError(status, code, null);
      },
      { saved: "refresh-1" },
    );
    await session.restore();
    expect(session.getState()).toEqual({ status: "unreachable" });
    expect(store.value).toBe("refresh-1");
  });

  it("shares one restore between concurrent callers", async () => {
    const { session, calls } = setup(
      ({ path }) => {
        if (path === "/auth/refresh") return tokens(2);
        return profile;
      },
      { saved: "refresh-1" },
    );
    await Promise.all([session.restore(), session.restore()]);
    expect(calls.map((c) => c.path)).toEqual(["/auth/refresh", "/me"]);
    expect(session.getState()).toEqual({ status: "signedIn", user: { ...user, onboarding_completed_at: null } });
  });

  it("clears an unreadable keystore entry and starts signed out", async () => {
    const { session, store } = setup(() => null, { saved: "refresh-1" });
    store.readRefreshToken = async () => {
      throw new Error("keystore unavailable");
    };
    await session.restore();
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("refuses a sign-in answer without tokens or a user", async () => {
    const { session, store } = setup(() => ({ ...tokens(1), user: { email: "a@example.com" } }));
    await expect(session.signIn("a@example.com", "pw")).rejects.toMatchObject({
      code: "bad_response",
    });
    expect(session.getState().status).toBe("loading");
    expect(store.value).toBeNull();
  });

  it("refuses a refresh answer without a usable token", async () => {
    const { session, store, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return { ...tokens(2), expires_in: 0 };
      return {};
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await expect(session.authorized("/me")).rejects.toMatchObject({ code: "bad_response" });
    expect(store.value).toBe("refresh-1");
  });

  it("signs out when the refreshed access token is refused too", async () => {
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      throw unauthenticated();
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.authorized("/me")).rejects.toBeInstanceOf(SignedOutError);
    expect(calls.map((c) => c.path)).toEqual(["/auth/login", "/me", "/auth/refresh", "/me"]);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("passes a 401 with another code through without refreshing", async () => {
    const { session, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new ApiError(401, "invalid_credentials", null);
    });
    await session.signIn("a@example.com", "pw");
    await expect(session.authorized("/me/password")).rejects.toMatchObject({
      status: 401,
      code: "invalid_credentials",
    });
    expect(calls.map((c) => c.path)).toEqual(["/auth/login", "/me/password"]);
    expect(session.getState().status).toBe("signedIn");
  });

  it("never sends a waiting request as the session that replaced its own", async () => {
    const refreshGate = gate();
    let logins = 0;
    const { session, calls, advance } = setup(async ({ path, options }) => {
      if (path === "/auth/login") {
        logins += 1;
        return { ...tokens(logins), user };
      }
      if (path === "/auth/refresh") {
        await refreshGate.promise;
        return tokens(9);
      }
      if (path === "/auth/logout") return undefined;
      return { token: options.accessToken };
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    // A's write waits on a refresh; A signs out and B signs in meanwhile.
    const pending = session.authorized("/groups/g1/expenses", { method: "POST", body: {} });
    await session.signOut();
    await session.signIn("b@example.com", "pw");
    refreshGate.release();
    await expect(pending).rejects.toBeInstanceOf(SignedOutError);
    expect(calls.filter((c) => c.path === "/groups/g1/expenses")).toEqual([]);
    expect(session.getState()).toEqual({ status: "signedIn", user });
  });

  it("does not retry a refused request as the session that replaced its own", async () => {
    const answer = gate();
    const sent = gate();
    let logins = 0;
    const { session, calls } = setup(async ({ path, options }) => {
      if (path === "/auth/login") {
        logins += 1;
        return { ...tokens(logins), user };
      }
      if (path === "/auth/refresh") return tokens(9);
      if (path === "/auth/logout") return undefined;
      if (options.accessToken === "access-1") {
        sent.release();
        await answer.promise;
        throw unauthenticated();
      }
      return { token: options.accessToken };
    });
    await session.signIn("a@example.com", "pw");
    const pending = session.authorized("/groups/g1/expenses", { method: "POST", body: {} });
    await sent.promise;
    await session.signOut();
    await session.signIn("b@example.com", "pw");
    answer.release();
    await expect(pending).rejects.toBeInstanceOf(SignedOutError);
    const writes = calls.filter((c) => c.path === "/groups/g1/expenses");
    expect(writes.map((c) => c.options.accessToken)).toEqual(["access-1"]);
    expect(calls.filter((c) => c.path === "/auth/refresh")).toEqual([]);
    expect(session.getState()).toEqual({ status: "signedIn", user });
  });

  it("gives the refresh call the longer refresh timeout", async () => {
    const { session, calls, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      return {};
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await session.authorized("/me");
    const refresh = calls.find((c) => c.path === "/auth/refresh");
    expect(refresh?.options.timeoutMs).toBe(REFRESH_TIMEOUT_MS);
    expect(calls.find((c) => c.path === "/me")?.options.timeoutMs).toBeUndefined();
  });

  it("keeps the old refresh token after a timed-out refresh and presents it again", async () => {
    let refreshes = 0;
    const { session, store, calls, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") {
        refreshes += 1;
        if (refreshes === 1) throw new NetworkError("timeout");
        return tokens(2);
      }
      return { ok: true };
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await expect(session.authorized("/me")).rejects.toEqual(new NetworkError("timeout"));
    expect(store.value).toBe("refresh-1");
    await expect(session.authorized("/me")).resolves.toEqual({ ok: true });
    const sentTokens = calls
      .filter((c) => c.path === "/auth/refresh")
      .map((c) => (c.options.body as { refresh_token: string }).refresh_token);
    expect(sentTokens).toEqual(["refresh-1", "refresh-1"]);
    expect(store.value).toBe("refresh-2");
  });

  it("signs out on the device at once, even while the API hangs", async () => {
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return new Promise(() => {});
    });
    await session.signIn("a@example.com", "pw");
    await session.signOut();
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
    expect(calls[1].path).toBe("/auth/logout");
  });

  it("refreshes once with the old token to sign out when the access token expired", async () => {
    const { session, store, calls, advance } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      return undefined;
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    await session.signOut();
    await session.lastRevoke;
    expect(calls.slice(1)).toEqual([
      {
        path: "/auth/refresh",
        options: {
          method: "POST",
          body: { refresh_token: "refresh-1" },
          timeoutMs: REFRESH_TIMEOUT_MS,
        },
      },
      { path: "/auth/logout", options: { method: "POST", accessToken: "access-2" } },
    ]);
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("leaves the store empty when sign-out runs while a token is being written", async () => {
    const writeGate = gate();
    const { session, store } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      return undefined;
    });
    const writing = gate();
    const write = store.writeRefreshToken;
    store.writeRefreshToken = async (token) => {
      writing.release();
      await writeGate.promise;
      await write(token);
    };
    const signingIn = session.signIn("a@example.com", "pw").catch((e: unknown) => e);
    await writing.promise;
    const signingOut = session.signOut();
    writeGate.release();
    await expect(signingIn).resolves.toBeInstanceOf(SignedOutError);
    await signingOut;
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(store.value).toBeNull();
  });

  it("reads the profile again, for example once the email is verified", async () => {
    const verified = { ...profile, email_verified_at: "2026-12-18T10:00:00Z" };
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/me") return verified;
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "pw");
    await session.refreshUser();
    expect(session.getState()).toEqual({
      status: "signedIn",
      user: { ...user, email_verified_at: "2026-12-18T10:00:00Z", onboarding_completed_at: null },
    });
  });

  it("takes in a profile answer only for the person signed in now", async () => {
    const { session } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "pw");
    session.acceptProfile({ ...profile, id: "someone-else", display_name: "Bilal" });
    expect(session.getState()).toEqual({ status: "signedIn", user });
    session.acceptProfile({ ...profile, display_name: "Ayesha K", locale: "ur" as const });
    expect(session.getState()).toEqual({
      status: "signedIn",
      user: { ...user, display_name: "Ayesha K", onboarding_completed_at: null },
    });
  });

  it("refreshes before the next request once the access token is expired by hand", async () => {
    const { session, calls } = setup(({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/auth/refresh") return tokens(2);
      if (path === "/me") return profile;
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "pw");
    session.expireAccessToken();
    await session.authorized("/me");
    expect(calls.map((c) => c.path)).toEqual(["/auth/login", "/auth/refresh", "/me"]);
    expect(calls[2].options.accessToken).toBe("access-2");
  });

  it("drops a profile that arrives after the person signed out", async () => {
    const wait = gate();
    const { session } = setup(async ({ path }) => {
      if (path === "/auth/login") return { ...tokens(1), user };
      if (path === "/me") {
        await wait.promise;
        return { ...profile, display_name: "Someone else" };
      }
      return undefined;
    });
    await session.signIn("a@example.com", "pw");
    const refreshing = session.refreshUser();
    await session.signOut();
    wait.release();
    await refreshing.catch(() => undefined);
    expect(session.getState()).toEqual({ status: "signedOut" });
  });

  it("does nothing when nobody is signed in", async () => {
    const { session, calls } = setup(() => null);
    await session.restore();
    await session.refreshUser();
    expect(calls).toHaveLength(0);
  });
});

async function waitForCall(calls: Call[], path: string, count: number): Promise<void> {
  for (let i = 0; i < 50 && calls.filter((c) => c.path === path).length < count; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

describe("Session.reauthenticate", () => {
  function signedIn(onLogin: (n: number) => unknown = (n) => ({ ...tokens(n), user })) {
    let logins = 0;
    const ctx = setup(({ path }) => {
      if (path === "/auth/login") {
        logins += 1;
        return onLogin(logins);
      }
      if (path === "/auth/logout") return undefined;
      throw new Error(`unexpected ${path}`);
    });
    return ctx;
  }

  it("signs in again, stays signed in, and ends the replaced sign-in with its own token", async () => {
    const { session, store, calls } = signedIn();
    await session.signIn("a@example.com", "pw");
    const seen: { token: string | null; superseded: boolean }[] = [];
    session.onSignOut(() => async (token, ended) => {
      seen.push({ token, superseded: ended.superseded() });
    });
    const states: string[] = [];
    session.subscribe(() => states.push(session.getState().status));
    await session.reauthenticate("pw");
    await session.lastRevoke;
    expect(states).toEqual(["signedIn"]);
    expect(store.value).toBe("refresh-2");
    expect(calls[1]).toMatchObject({ path: "/auth/login", options: { body: { email: "a@example.com", password: "pw" } } });
    expect(calls[2]).toMatchObject({ path: "/auth/logout", options: { accessToken: "access-1" } });
    expect(seen).toEqual([{ token: "access-1", superseded: true }]);
    await session.authorized("/me").catch(() => undefined);
    expect(calls[3].options.accessToken).toBe("access-2");
  });

  it("keeps the current sign-in when the password is wrong", async () => {
    const { session, store, calls } = signedIn((n) => {
      if (n === 1) return { ...tokens(1), user };
      throw new ApiError(401, "invalid_credentials", null);
    });
    await session.signIn("a@example.com", "pw");
    const task = jest.fn();
    session.onSignOut(task);
    await expect(session.reauthenticate("wrong")).rejects.toMatchObject({ code: "invalid_credentials" });
    expect(session.getState().status).toBe("signedIn");
    expect(store.value).toBe("refresh-1");
    expect(task).not.toHaveBeenCalled();
    expect(calls.some((c) => c.path === "/auth/logout")).toBe(false);
  });

  it("drops the new sign-in when the person signed out meanwhile", async () => {
    const answer = gate();
    let logins = 0;
    const { session, calls } = setup(async ({ path }) => {
      if (path === "/auth/login") {
        logins += 1;
        if (logins === 2) await answer.promise;
        return { ...tokens(logins), user };
      }
      return undefined;
    });
    await session.signIn("a@example.com", "pw");
    const pending = session.reauthenticate("pw");
    await session.signOut();
    answer.release();
    await expect(pending).rejects.toBeInstanceOf(SignedOutError);
    await session.lastRevoke;
    expect(session.getState()).toEqual({ status: "signedOut" });
    expect(calls.filter((c) => c.path === "/auth/logout").map((c) => c.options.accessToken)).toContain(
      "access-2",
    );
  });

  it("an old-session request refused after reauthenticate doesn't sign out and doesn't hang", async () => {
    const answer = gate();
    let logins = 0;
    const { session, calls } = setup(async ({ path, options }) => {
      if (path === "/auth/login") {
        logins += 1;
        return { ...tokens(logins), user };
      }
      if (path === "/auth/logout") return undefined;
      if (path === "/me") {
        if (options.accessToken === "access-1") {
          // Still out while the sign-in is replaced, then refused: that session ended.
          await answer.promise;
          throw unauthenticated();
        }
        return profile;
      }
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "pw");
    const read = session.authorized("/me");
    await session.reauthenticate("pw");
    answer.release();
    await expect(read).resolves.toEqual(profile);
    expect(session.getState().status).toBe("signedIn");
    expect(calls.filter((c) => c.path === "/me").map((c) => c.options.accessToken)).toEqual([
      "access-1",
      "access-2",
    ]);
  });

  it("an old-session request waiting on a refresh during reauthenticate uses the new sign-in", async () => {
    const refreshed = gate();
    let logins = 0;
    const { session, advance, calls } = setup(async ({ path, options }) => {
      if (path === "/auth/login") {
        logins += 1;
        return { ...tokens(logins), user };
      }
      if (path === "/auth/refresh") {
        await refreshed.promise;
        throw new ApiError(401, "invalid_refresh_token", null);
      }
      if (path === "/auth/logout") return undefined;
      if (path === "/me") return { ...profile, token: options.accessToken };
      throw new Error(`unexpected ${path}`);
    });
    await session.signIn("a@example.com", "pw");
    advance(900_000);
    const read = session.authorized("/me");
    await Promise.resolve();
    await session.reauthenticate("pw");
    refreshed.release();
    await expect(read).resolves.toMatchObject({ token: "access-2" });
    expect(session.getState().status).toBe("signedIn");
    expect(calls.some((c) => c.path === "/auth/refresh")).toBe(true);
  });

  it("still ends the replaced sign-in when a sign-out lands while the new one begins", async () => {
    const written = gate();
    let logins = 0;
    let writes = 0;
    const { session, store, calls } = setup(({ path }) => {
      if (path === "/auth/login") {
        logins += 1;
        return { ...tokens(logins), user };
      }
      if (path === "/auth/logout") return undefined;
      throw new Error(`unexpected ${path}`);
    });
    const write = store.writeRefreshToken;
    store.writeRefreshToken = async (token: string) => {
      writes += 1;
      if (writes === 2) await written.promise;
      await write(token);
    };
    await session.signIn("a@example.com", "pw");
    const pending = session.reauthenticate("pw");
    await waitForCall(calls, "/auth/login", 2);
    // The sign-out's store clear queues behind the write it interrupts.
    const out = session.signOut();
    written.release();
    await out;
    await expect(pending).rejects.toBeInstanceOf(SignedOutError);
    await session.lastRevoke;
    expect(session.getState()).toEqual({ status: "signedOut" });
    const revoked = calls.filter((c) => c.path === "/auth/logout").map((c) => c.options.accessToken);
    expect(revoked).toEqual(expect.arrayContaining(["access-1", "access-2"]));
  });

  it("refuses without a signed-in person with an email", async () => {
    const { session, calls } = signedIn((n) => ({ ...tokens(n), user: { ...user, email: null } }));
    await expect(session.reauthenticate("pw")).rejects.toBeInstanceOf(SignedOutError);
    await session.signIn("a@example.com", "pw");
    await expect(session.reauthenticate("pw")).rejects.toBeInstanceOf(SignedOutError);
    expect(calls.filter((c) => c.path === "/auth/login")).toHaveLength(1);
  });
});

