/**
 * The signed-in session: who is signed in, and the tokens that prove it.
 *
 * - The access token (15 minutes) is kept in memory only. The refresh token
 *   (30 days, rotated on every use) is kept in memory and in the secure store.
 * - The API revokes the whole session if a refresh token is ever used twice, so
 *   refreshes are single-flight: concurrent callers share one refresh.
 * - A request answered 401 is retried once after a refresh. If the refresh
 *   token is refused, the session ends locally and SignedOutError is thrown.
 * - Losing the network never signs anyone out.
 * - Nothing here logs tokens or personal data.
 */

import { ApiError, NetworkError, SignedOutError } from "../api/errors";
import { request as httpRequest, type RequestOptions } from "../api/http";
import type { Account, Profile, SignInResponse, TokenResponse } from "../api/types";
import { secureTokenStore, type TokenStore } from "./tokenStore";

/** Refresh this long before the access token expires, to allow for clock skew. */
export const EXPIRY_MARGIN_MS = 60_000;

export type SessionState =
  | { status: "loading" }
  | { status: "signedOut" }
  | { status: "unreachable" }
  | { status: "signedIn"; user: Account };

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
  private access: AccessToken | null = null;
  private refreshToken: string | null = null;
  private refreshing: Promise<string> | null = null;
  // Bumped on every sign-in and sign-out, so a refresh that finishes after the
  // session changed cannot bring the old session back.
  private generation = 0;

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

  // ------------------------------------------------------------ start-up

  /** Pick up the session saved on this device, if any. Safe to call again to retry. */
  async restore(): Promise<void> {
    const generation = this.generation;
    let saved: string | null;
    try {
      saved = await this.store.readRefreshToken();
    } catch {
      saved = null;
    }
    if (generation !== this.generation) return;
    if (!saved) {
      this.setState({ status: "signedOut" });
      return;
    }
    this.refreshToken = saved;
    try {
      const profile = await this.authorized<Profile>("/me");
      if (generation !== this.generation) return;
      this.setState({ status: "signedIn", user: toAccount(profile) });
    } catch (error) {
      if (generation !== this.generation) return;
      if (error instanceof NetworkError) {
        this.setState({ status: "unreachable" });
      } else if (!(error instanceof SignedOutError)) {
        // An unexpected answer: start clean rather than keep a doubtful session.
        await this.endLocally();
      }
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

  async register(email: string, password: string, displayName: string): Promise<void> {
    const response = await this.http<SignInResponse>("/auth/register", {
      method: "POST",
      body: { email, password, display_name: displayName },
    });
    await this.begin(response);
  }

  /** Sign out on this device. The API is told when it can be reached. */
  async signOut(): Promise<void> {
    await this.revokeThenEnd("/auth/logout");
  }

  /** Sign out on every device. */
  async signOutEverywhere(): Promise<void> {
    await this.revokeThenEnd("/auth/logout-all");
  }

  private async revokeThenEnd(path: string): Promise<void> {
    try {
      const token = this.access && this.access.expiresAt > this.now() ? this.access.token : null;
      if (token) await this.http<void>(path, { method: "POST", accessToken: token });
    } catch {
      // Signing out locally must work offline too; the refresh token expires on its own.
    }
    await this.endLocally();
  }

  private async begin(response: SignInResponse): Promise<void> {
    this.generation += 1;
    this.refreshing = null;
    await this.keepTokens(response);
    this.setState({ status: "signedIn", user: response.user });
  }

  private async endLocally(): Promise<void> {
    this.generation += 1;
    this.access = null;
    this.refreshToken = null;
    this.refreshing = null;
    try {
      await this.store.clear();
    } catch {
      // Nothing more can be done; the token is useless once revoked or expired.
    }
    this.setState({ status: "signedOut" });
  }

  private async keepTokens(tokens: TokenResponse): Promise<void> {
    this.access = {
      token: tokens.access_token,
      expiresAt: this.now() + tokens.expires_in * 1000,
    };
    this.refreshToken = tokens.refresh_token;
    try {
      await this.store.writeRefreshToken(tokens.refresh_token);
    } catch {
      // Never leave an older, already used token behind: the next launch would
      // present it and the API would revoke this session for reuse.
      try {
        await this.store.clear();
      } catch {
        // Ignored: see above.
      }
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
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        if (generation === this.generation) await this.endLocally();
        throw new SignedOutError();
      }
      throw error;
    }
    if (generation !== this.generation) throw new SignedOutError();
    await this.keepTokens(tokens);
    return tokens.access_token;
  }

  // ------------------------------------------------------------ requests

  /** Call the API as the signed-in user, refreshing the access token as needed. */
  async authorized<T>(path: string, options: Omit<RequestOptions, "accessToken"> = {}): Promise<T> {
    const first = await this.accessToken();
    try {
      return await this.http<T>(path, { ...options, accessToken: first });
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401) throw error;
    }
    // The access token was refused (revoked or expired early): refresh once,
    // unless another caller already did while this request was out.
    if (this.access?.token === first) this.access = null;
    const second = await this.accessToken();
    try {
      return await this.http<T>(path, { ...options, accessToken: second });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        await this.endLocally();
        throw new SignedOutError();
      }
      throw error;
    }
  }
}

function toAccount(profile: Profile): Account {
  return {
    id: profile.id,
    email: profile.email,
    display_name: profile.display_name,
    email_verified_at: profile.email_verified_at,
    last_active_workspace_id: profile.last_active_workspace_id,
  };
}

/** The app's one session. */
export const session = new Session();
