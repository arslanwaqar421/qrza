import type { NextRequest, NextResponse } from "next/server";

import { callBackend, type BackendCall } from "./backend";
import { clearTokens, parseTokenPair, readTokens, setTokens, type TokenPair } from "./cookies";
import { problem, relay } from "./problem";
import { refreshOnce, RefreshUnavailableError, type RefreshResult } from "./refresh";

/**
 * The API call failed (unreachable, timed out, reset) after a refresh had
 * already spent the old refresh token. The new pair must still reach the
 * browser, or its next request presents the spent token and the API revokes
 * the whole session.
 */
export class CallFailedAfterRefreshError extends Error {
  constructor(
    readonly refreshed: TokenPair,
    readonly failure: unknown,
  ) {
    super("API call failed after a session refresh");
  }
}

export interface SessionCallResult {
  /** The API's answer, or null when there is no usable session. */
  response: Response | null;
  /** New tokens to store, when the call had to refresh. */
  refreshed?: TokenPair;
  /** True when the session is gone and its cookies should be cleared. */
  signedOut: boolean;
}

/**
 * Exchange a refresh token. Only the API's 401 (invalid_refresh_token) means
 * the session is gone; anything else throws RefreshUnavailableError.
 */
async function exchange(refreshToken: string, from: NextRequest): Promise<RefreshResult> {
  let response: Response;
  try {
    response = await callBackend({
      method: "POST",
      path: "/auth/refresh",
      body: JSON.stringify({ refresh_token: refreshToken }),
      from,
    });
  } catch {
    throw new RefreshUnavailableError();
  }
  if (response.status === 401) {
    await response.body?.cancel();
    return { ok: false };
  }
  if (!response.ok) {
    await response.body?.cancel();
    throw new RefreshUnavailableError(response.headers.get("retry-after"));
  }
  const pair = parseTokenPair(await response.json().catch(() => null));
  if (!pair) throw new RefreshUnavailableError();
  return { ok: true, pair };
}

/**
 * Make an API call as the signed-in user. Refreshes the access token (once)
 * when its cookie has expired or the API answers 401, and reports the new pair
 * so the route can store it. Throws RefreshUnavailableError when a needed
 * refresh cannot be done now, CallFailedAfterRefreshError when the API call
 * fails after a refresh, and the fetch error when the API is unreachable.
 * A route that makes several calls passes the pair an earlier call refreshed
 * as `tokens`, so the spent refresh token is never presented again.
 */
export async function callAsUser(
  request: NextRequest,
  call: Omit<BackendCall, "accessToken" | "from">,
  tokens?: TokenPair,
): Promise<SessionCallResult> {
  const { access, refresh } = tokens
    ? { access: tokens.access_token, refresh: tokens.refresh_token }
    : readTokens(request);
  let refreshed: TokenPair | undefined;

  const refreshNow = async (): Promise<boolean> => {
    if (!refresh) return false;
    const result = await refreshOnce(refresh, (token) => exchange(token, request));
    if (!result.ok) return false;
    refreshed = result.pair;
    return true;
  };

  let token = access;
  if (!token) {
    if (!(await refreshNow())) return { response: null, signedOut: true };
    token = refreshed!.access_token;
  }

  const send = async (accessToken: string): Promise<Response> => {
    try {
      return await callBackend({ ...call, accessToken, from: request });
    } catch (error) {
      if (refreshed) throw new CallFailedAfterRefreshError(refreshed, error);
      throw error;
    }
  };

  let response = await send(token);
  if (response.status === 401 && !refreshed) {
    await response.body?.cancel();
    if (!(await refreshNow())) return { response: null, signedOut: true };
    response = await send(refreshed!.access_token);
  }
  if (response.status === 401) {
    await response.body?.cancel();
    return { response: null, signedOut: true };
  }
  return { response, refreshed, signedOut: false };
}

/**
 * The answer for a callAsUser that threw: 503 for a refresh that can wait, else
 * 502, carrying the new cookies when a refresh had already succeeded.
 */
export function callFailed(error: unknown): NextResponse {
  if (error instanceof CallFailedAfterRefreshError) {
    const response = problem(502, "api_unreachable");
    setTokens(response, error.refreshed);
    return response;
  }
  if (error instanceof RefreshUnavailableError) {
    return problem(
      503,
      "session_refresh_unavailable",
      undefined,
      error.retryAfter ? { "Retry-After": error.retryAfter } : {},
    );
  }
  return problem(502, "api_unreachable");
}

/**
 * Make one API call as the signed-in user and answer the browser with the
 * result: the API's JSON or empty body, new cookies after a refresh, and
 * cleared cookies when the session is gone.
 */
export async function relayAsUser(
  request: NextRequest,
  call: Omit<BackendCall, "accessToken" | "from">,
): Promise<NextResponse> {
  let result;
  try {
    result = await callAsUser(request, call);
  } catch (error) {
    return callFailed(error);
  }
  if (result.signedOut || !result.response) {
    const response = problem(401, "unauthenticated");
    clearTokens(response);
    return response;
  }
  let response: NextResponse;
  try {
    response = await relay(result.response, ["content-type", "retry-after"]);
  } catch {
    response = problem(502, "api_unreachable");
  }
  if (result.refreshed) setTokens(response, result.refreshed);
  return response;
}
