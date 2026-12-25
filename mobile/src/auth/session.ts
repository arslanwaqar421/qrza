/**
 * The signed-in session: who is signed in, and the tokens that prove it.
 *
 * - The access token (15 minutes) is kept in memory only. The refresh token
 *   (30 days, rotated on every use) is kept in memory and in the secure store.
 * - The API revokes the whole session if a refresh token is ever used twice, so
 *   refreshes are single-flight: concurrent callers share one refresh.
 * - A request answered 401 "unauthenticated" is retried once after a refresh.
 *   If the refresh token is refused, the session ends locally and
 *   SignedOutError is thrown.
 * - Only a refused token signs anyone out: losing the network, rate limits and
 *   server errors never do.
 * - Signing out ends the session on this device at once; telling the API is
 *   best effort and happens in the background.
 * - Signing out everywhere waits for the API: the session ends here only once
 *   the API confirms, so a failure never looks like a success.
 * - Every secure-store read, write and clear runs in order through one queue,
 *   so a slow write can never land after a sign-out cleared the store.
 * - Nothing here logs tokens or personal data.
 */

import { ApiError, SignedOutError } from "../api/errors";
import { REFRESH_TIMEOUT_MS, request as httpRequest, type RequestOptions } from "../api/http";
import type { Account, Profile, SignInResponse, TokenResponse } from "../api/types";
import { secureTokenStore, type TokenStore } from "./tokenStore";

/** Refresh this long before the access token expires, to allow for clock skew. */
export const EXPIRY_MARGIN_MS = 60_000;

export type SessionState =
  | { status: "loading" }
  | { status: "signedOut" }
  | { status: "unreachable" }
  | { status: "signedIn"; user: Account };

/**
 * Work to do when the person signs out, in two steps; see Session.onSignOut.
 * The task itself runs synchronously as the sign-out starts and may return the
 * rest of the work, which runs later.
 */
export type SignOutTask = () => SignOutFinish | void;

/**
 * The rest of a sign-out's work: `accessToken` is still valid for the ended
 * sign-in when one could be had, or null; `ended.superseded()` turns true once
 * a newer sign-in has started, whose state must then be left alone.
 */
export type SignOutFinish = (accessToken: string | null, ended: EndedSignIn) => Promise<void>;

export type EndedSignIn = { superseded: () => boolean };

export type Requester = <T>(path: string, options?: RequestOptions) => Promise<T>;

type Deps = {
  request?: Requester;
  store?: TokenStore;
  now?: () => number;
};

type AccessToken = { token: string; expiresAt: number };

export class Session {
  private state: SessionState = { status: "loading" };
  private listeners = new Set<() => void>();
  private signOutTasks = new Set<SignOutTask>();
  private access: AccessToken | null = null;
  private refreshToken: string | null = null;
  private refreshing: Promise<string> | null = null;
  private restoring: Promise<void> | null = null;
  private storeQueue: Promise<unknown> = Promise.resolve();
  // Bumped on every sign-in and sign-out, so a refresh that finishes after the
  // session changed cannot bring the old session back.
  private generation = 0;
  // The first generation of the current sign-in, counting re-authentications
  // (a new sign-in of the same person that replaces this one) as the same.
  private lineStart = 0;

  /** The latest background revoke started by a sign-out; tests await it. */
  lastRevoke: Promise<void> = Promise.resolve();

  private readonly http: Requester;
  private readonly store: TokenStore;
  private readonly now: () => number;

  constructor(deps: Deps = {}) {
    this.http = deps.request ?? httpRequest;
    this.store = deps.store ?? secureTokenStore;
    this.now = deps.now ?? Date.now;
  }

  // ------------------------------------------------------------ state

  getState = (): SessionState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private setState(next: SessionState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }

  /** Replace the signed-in user's details, for example after editing a profile. */
  updateUser(user: Account): void {
    if (this.state.status === "signedIn") this.setState({ status: "signedIn", user });
  }

  /**
   * Forget the access token, so the next request refreshes first. After a
   * password change the API stops accepting it; the refresh token stays valid.
   */
  expireAccessToken(): void {
    this.access = null;
  }

  /**
   * Take in a profile the API just answered with (GET or PATCH /me). One for
   * anyone but the person signed in now (an answer that arrived after a
   * sign-out and a new sign-in) is dropped.
   */
  acceptProfile(profile: Profile): void {
    if (this.state.status !== "signedIn" || !isAccount(profile)) return;
    if (profile.id !== this.state.user.id) return;
    this.updateUser(toAccount(profile));
  }

  /**
   * Read the signed-in person's profile again, for example once their email
   * is verified. A profile that arrives after the session changed is dropped.
   */
  async refreshUser(): Promise<void> {
    if (this.state.status !== "signedIn") return;
    const generation = this.generation;
    const profile = await this.authorized<Profile>("/me");
    if (generation !== this.generation || !isAccount(profile)) return;
    this.updateUser(toAccount(profile));
  }

  // ------------------------------------------------------------ start-up

  /**
   * Pick up the session saved on this device, if any. Safe to call again to
   * retry; concurrent calls share one attempt.
   */
  restore(): Promise<void> {
    if (!this.restoring) {
      this.restoring = this.runRestore().finally(() => {
        this.restoring = null;
      });
    }
    return this.restoring;
  }

  private async runRestore(): Promise<void> {
    const generation = this.generation;
    let saved: string | null;
    try {
      saved = await this.serial(() => this.store.readRefreshToken());
    } catch {
      // An unreadable entry cannot be trusted: drop it and start signed out.
      if (generation === this.generation) await this.endLocally();
      return;
    }
    if (generation !== this.generation || this.state.status === "signedIn") return;
    if (this.refreshToken === null) {
      if (!saved) {
        this.setState({ status: "signedOut" });
        return;
      }
      this.refreshToken = saved;
    }
    try {
      const profile = await this.authorized<Profile>("/me");
      if (generation !== this.generation) return;
      this.setState({ status: "signedIn", user: toAccount(profile) });
    } catch (error) {
      if (generation !== this.generation) return;
      // Only a refused token ends the session (that already happened); for
      // anything else keep the token so the person can retry.
      if (!(error instanceof SignedOutError)) this.setState({ status: "unreachable" });
    }
  }

  // ------------------------------------------------------------ sign in and out

  async signIn(email: string, password: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
    });
    await this.begin(response);
  }

  /**
   * Redeem the ticket a deactivated account's sign-in was answered with (`POST
   * /auth/reactivate`) and sign in. The ticket is single-use and never kept.
   */
  async reactivate(ticket: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/reactivate", {
      method: "POST",
      body: { ticket },
    });
    await this.begin(response);
  }

  /**
   * Redeem the ticket that cancels a requested deletion (`POST
   * /auth/cancel-deletion`) and sign in, as `reactivate` does.
   */
  async cancelDeletion(ticket: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/cancel-deletion", {
      method: "POST",
      body: { ticket },
    });
    await this.begin(response);
  }

  /** A single-use nonce for a provider sign-in (`POST /auth/oauth/nonce`). */
  async oauthNonce(): Promise<string> {
    const response = await this.http<{ nonce?: unknown }>("/auth/oauth/nonce", {
      method: "POST",
    });
    if (typeof response?.nonce !== "string" || !response.nonce) {
      throw new ApiError(200, "bad_response", null);
    }
    return response.nonce;
  }

  /**
   * Sign in with a Google ID token that carries `nonce` (`POST
   * /auth/oauth/google`). A new account (201) and an existing one (200) are
   * signed in alike.
   */
  async signInWithGoogle(idToken: string, nonce: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/oauth/google", {
      method: "POST",
      body: { id_token: idToken, nonce },
    });
    await this.begin(response);
  }

  /**
   * Sign in again with the password, for reads that need a recent sign-in
   * (revealing a payment account number). The person stays signed in: the new
   * sign-in takes over at once, and the one it replaces ends as a sign-out
   * would, its sign-out tasks run and the API told in the background
   * (`lastRevoke`). Throws ApiError (invalid_credentials, ...) and keeps the
   * current sign-in; SignedOutError when nobody with an email is signed in.
   */
  async reauthenticate(password: string): Promise<void> {
    const before = this.state;
    if (before.status !== "signedIn" || before.user.email === null) throw new SignedOutError();
    const generation = this.generation;
    const response = await this.http<SignInResponse>("/auth/login", {
      method: "POST",
      body: { email: before.user.email, password },
    });
    if (!isTokenResponse(response) || !isAccount(response.user)) {
      throw new ApiError(200, "bad_response", null);
    }
    if (generation !== this.generation || response.user.id !== before.user.id) {
      // Signed out (or someone else signed in) meanwhile: the new sign-in is not used.
      this.lastRevoke = this.revoke("/auth/logout", response.access_token, null, [], {
        superseded: () => true,
      });
      throw new SignedOutError();
    }
    const current = this.access;
    const access =
      current && current.expiresAt - EXPIRY_MARGIN_MS > this.now() ? current.token : null;
    const refresh = this.refreshToken;
    const line = this.lineStart;
    // Taken before the new sign-in starts, so nothing of it is in reach.
    const finishes = this.startSignOutTasks();
    // The replaced sign-in is always superseded: a newer one exists.
    const replaced: EndedSignIn = { superseded: () => true };
    try {
      await this.begin(response);
      // Requests the replaced sign-in started carry on with the new one.
      this.lineStart = line;
    } finally {
      // Ended at the API even when a sign-out landed while the new one began.
      this.lastRevoke =
        access || refresh
          ? this.revoke("/auth/logout", access, refresh, finishes, replaced)
          : this.finishSignOutTasks(finishes, null, replaced);
    }
  }

  /** Whether a request started in `generation` may still run now. */
  private continues(generation: number): boolean {
    return generation >= this.lineStart && generation <= this.generation;
  }

  async register(email: string, password: string, displayName: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/register", {
      method: "POST",
      body: { email, password, display_name: displayName },
    });
    await this.begin(response);
  }

  /**
   * Run `task` whenever the person signs out. It is called synchronously as
   * the sign-out starts, before anything of a newer sign-in can exist, so it
   * can take what belongs to the ended sign-in. What it returns runs before
   * the API is told: with an access token still valid for the ended sign-in
   * when one can be had (that may take a refresh round trip), or null when the
   * API can't be reached or already ended every sign-in. A newer sign-in may
   * have started by then; `ended.superseded()` says so. Tasks are best effort:
   * their failures are ignored.
   */
  onSignOut(task: SignOutTask): () => void {
    this.signOutTasks.add(task);
    return () => {
      this.signOutTasks.delete(task);
    };
  }

  /** Start every sign-out task now; returns what runs once a token is known. */
  private startSignOutTasks(): SignOutFinish[] {
    const finishes: SignOutFinish[] = [];
    for (const task of this.signOutTasks) {
      try {
        const finish = task();
        if (finish) finishes.push(finish);
      } catch {
        // Ignored: signing out goes on.
      }
    }
    return finishes;
  }

  private async finishSignOutTasks(
    finishes: SignOutFinish[],
    accessToken: string | null,
    ended: EndedSignIn,
  ): Promise<void> {
    await Promise.all(
      finishes.map(async (finish) => {
        try {
          await finish(accessToken, ended);
        } catch {
          // Ignored: signing out goes on.
        }
      }),
    );
  }

  /** Sign out on this device at once; the API is told in the background. */
  async signOut(): Promise<void> {
    await this.endThenRevoke("/auth/logout");
  }

  /**
   * Sign out on every device. The API is told first, with a fresh access token
   * if needed; only once it confirms does the session end here. On any failure
   * the session is kept and the error is thrown (SignedOutError means the
   * session had already ended).
   */
  async signOutEverywhere(): Promise<void> {
    await this.close<void>("/auth/logout-all");
  }

  /**
   * Deactivate the signed-in person's account (`POST /me/deactivate`). The API
   * ends every sign-in itself, so, as with signing out everywhere, the session
   * ends here only once it confirms; any failure keeps the session and throws.
   */
  async deactivate(): Promise<void> {
    await this.close<void>("/me/deactivate");
  }

  /**
   * Ask for the signed-in person's account to be deleted (`POST
   * /me/deletion-request`); the session ends as in `deactivate`. Returns when
   * the account will be deleted.
   */
  async requestDeletion(): Promise<string> {
    const answer = await this.close<{ deletion_at: string }>("/me/deletion-request");
    return answer.deletion_at;
  }

  /** A call after which the API has already ended every sign-in. */
  private async close<T>(path: string): Promise<T> {
    const generation = this.generation;
    const answer = await this.authorized<T>(path, { method: "POST" });
    if (generation === this.generation) {
      const finishes = this.startSignOutTasks();
      await this.finishSignOutTasks(finishes, null, {
        superseded: () => this.generation !== generation,
      });
      await this.endLocally();
    }
    return answer;
  }

  private async endThenRevoke(path: string): Promise<void> {
    const current = this.access;
    const access =
      current && current.expiresAt - EXPIRY_MARGIN_MS > this.now() ? current.token : null;
    const refresh = this.refreshToken;
    // Taken before the session ends, so nothing of a newer sign-in is in reach.
    const finishes = this.startSignOutTasks();
    const ended = this.endLocally();
    // endLocally bumped the generation synchronously; a newer sign-in bumps it again.
    const after = this.generation;
    const signIn: EndedSignIn = { superseded: () => this.generation !== after };
    this.lastRevoke =
      access || refresh
        ? this.revoke(path, access, refresh, finishes, signIn)
        : this.finishSignOutTasks(finishes, null, signIn);
    await ended;
  }

  /** Best effort: offline, the refresh token simply expires on its own. */
  private async revoke(
    path: string,
    access: string | null,
    refresh: string | null,
    finishes: SignOutFinish[],
    signIn: EndedSignIn,
  ): Promise<void> {
    let token = access;
    try {
      if (!token && refresh) {
        // One refresh, only to get an access token for the logout call; the
        // result is never kept.
        const tokens = await this.http<TokenResponse>("/auth/refresh", {
          method: "POST",
          body: { refresh_token: refresh },
          timeoutMs: REFRESH_TIMEOUT_MS,
        });
        if (isTokenResponse(tokens)) token = tokens.access_token;
      }
    } catch {
      // Offline or refused: the tasks run without a token.
    }
    await this.finishSignOutTasks(finishes, token, signIn);
    try {
      if (token) await this.http<void>(path, { method: "POST", accessToken: token });
    } catch {
      // Ignored: the device is already signed out.
    }
  }

  private async begin(response: SignInResponse): Promise<void> {
    if (!isTokenResponse(response) || !isAccount(response.user)) {
      throw new ApiError(200, "bad_response", null);
    }
    this.generation += 1;
    this.lineStart = this.generation;
    this.refreshing = null;
    await this.keepTokens(response, this.generation);
    this.setState({ status: "signedIn", user: response.user });
  }

  private async endLocally(): Promise<void> {
    this.generation += 1;
    this.lineStart = this.generation;
    this.access = null;
    this.refreshToken = null;
    this.refreshing = null;
    this.setState({ status: "signedOut" });
    await this.clearStore();
  }

  /** Run store operations one at a time, in the order they were asked for. */
  private serial<T>(operation: () => Promise<T>): Promise<T> {
    const run = this.storeQueue.then(operation);
    this.storeQueue = run.catch(() => undefined);
    return run;
  }

  private clearStore(): Promise<void> {
    return this.serial(() => this.store.clear()).catch(() => {
      // Nothing more can be done; the token is useless once revoked or expired.
    });
  }

  private async keepTokens(tokens: TokenResponse, generation: number): Promise<void> {
    this.access = {
      token: tokens.access_token,
      expiresAt: this.now() + tokens.expires_in * 1000,
    };
    this.refreshToken = tokens.refresh_token;
    try {
      await this.serial(() => this.store.writeRefreshToken(tokens.refresh_token));
    } catch {
      // Never leave an older, already used token behind: the next launch would
      // present it and the API would revoke this session for reuse.
      await this.clearStore();
    }
    if (generation !== this.generation) {
      // Signed out while writing. A newer session's own write is queued after
      // this one, so only clear when no session holds a token.
      if (this.refreshToken === null) await this.clearStore();
      throw new SignedOutError();
    }
  }

  // ------------------------------------------------------------ tokens

  private async accessToken(): Promise<string> {
    if (this.access && this.access.expiresAt - EXPIRY_MARGIN_MS > this.now()) {
      return this.access.token;
    }
    return this.refresh();
  }

  /** One refresh at a time; everyone waiting gets the same new access token. */
  private refresh(): Promise<string> {
    if (!this.refreshing) {
      const generation = this.generation;
      this.refreshing = this.runRefresh(generation).finally(() => {
        if (this.generation === generation) this.refreshing = null;
      });
    }
    return this.refreshing;
  }

  private async runRefresh(generation: number): Promise<string> {
    const token = this.refreshToken;
    if (!token) throw new SignedOutError();
    let tokens: TokenResponse;
    try {
      tokens = await this.http<TokenResponse>("/auth/refresh", {
        method: "POST",
        body: { refresh_token: token },
        timeoutMs: REFRESH_TIMEOUT_MS,
      });
    } catch (error) {
      // Any failure other than a refused token (offline, timeout, server
      // error) keeps the old refresh token, so the next refresh presents it
      // again; the API accepts a just-rotated token for a short while.
      if (error instanceof ApiError && error.status === 401) {
        if (generation === this.generation) await this.endLocally();
        throw new SignedOutError();
      }
      throw error;
    }
    if (generation !== this.generation) throw new SignedOutError();
    if (!isTokenResponse(tokens)) throw new ApiError(200, "bad_response", null);
    await this.keepTokens(tokens, generation);
    return tokens.access_token;
  }

  // ------------------------------------------------------------ requests

  /**
   * Call the API as the signed-in user, refreshing the access token as needed.
   *
   * A request only ever runs as the session it started in: if that session
   * ends or a new sign-in replaces it while the request waits, it fails with
   * SignedOutError and is never sent with the new session's token, so one
   * person's write can never run as someone else. The one exception is a
   * re-authentication, the same person's new sign-in: a request of the
   * sign-in it replaced carries on with the new one.
   */
  async authorized<T>(path: string, options: Omit<RequestOptions, "accessToken"> = {}): Promise<T> {
    const generation = this.generation;
    const tokenFor = async (): Promise<string> => {
      let token: string;
      try {
        token = await this.accessToken();
      } catch (error) {
        // A refresh of the replaced sign-in fails once it is replaced: take
        // the new sign-in's token instead.
        const replaced = generation !== this.generation && this.continues(generation);
        if (!(error instanceof SignedOutError) || !replaced) throw error;
        token = await this.accessToken();
      }
      if (!this.continues(generation)) throw new SignedOutError();
      return token;
    };
    const first = await tokenFor();
    try {
      return await this.http<T>(path, { ...options, accessToken: first });
    } catch (error) {
      if (!isRejectedToken(error)) throw error;
    }
    if (!this.continues(generation)) throw new SignedOutError();
    // The access token was refused (revoked or expired early): refresh once,
    // unless another caller already did while this request was out.
    if (this.access?.token === first) this.access = null;
    const second = await tokenFor();
    try {
      return await this.http<T>(path, { ...options, accessToken: second });
    } catch (error) {
      if (!isRejectedToken(error)) throw error;
      if (this.continues(generation)) await this.endLocally();
      throw new SignedOutError();
    }
  }
}

/** Only this answer means the access token itself was refused. */
function isRejectedToken(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401 && error.code === "unauthenticated";
}

function isTokenResponse(value: unknown): value is TokenResponse {
  if (typeof value !== "object" || value === null) return false;
  const tokens = value as Partial<TokenResponse>;
  return (
    typeof tokens.access_token === "string" &&
    tokens.access_token !== "" &&
    typeof tokens.refresh_token === "string" &&
    tokens.refresh_token !== "" &&
    typeof tokens.expires_in === "number" &&
    Number.isFinite(tokens.expires_in) &&
    tokens.expires_in > 0
  );
}

function isAccount(value: unknown): value is Account {
  return typeof value === "object" && value !== null && typeof (value as Account).id === "string";
}

function toAccount(profile: Profile): Account {
  return {
    id: profile.id,
    email: profile.email,
    display_name: profile.display_name,
    email_verified_at: profile.email_verified_at,
    last_active_workspace_id: profile.last_active_workspace_id,
    onboarding_completed_at: profile.onboarding_completed_at,
    avatar_id: profile.avatar_id ?? null,
  };
}

/** The app's one session. */
export const session = new Session();
