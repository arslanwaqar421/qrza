import type { NextRequest, NextResponse } from "next/server";

import { callBackend, type BackendCall } from "./backend";
import { parseTokenPair, readTokens, type TokenPair } from "./cookies";
import { problem } from "./problem";
import { refreshOnce, RefreshUnavailableError, type RefreshResult } from "./refresh";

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
 * refresh cannot be done now, and the fetch error when the API is unreachable.
 */
export async function callAsUser(
  request: NextRequest,
  call: Omit<BackendCall, "accessToken" | "from">,
): Promise<SessionCallResult> {
  const { access, refresh } = readTokens(request);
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

  let response = await callBackend({ ...call, accessToken: token, from: request });
  if (response.status === 401 && !refreshed) {
    await response.body?.cancel();
    if (!(await refreshNow())) return { response: null, signedOut: true };
    response = await callBackend({ ...call, accessToken: refreshed!.access_token, from: request });
  }
  if (response.status === 401) {
    await response.body?.cancel();
    return { response: null, signedOut: true };
  }
  return { response, refreshed, signedOut: false };
}

/** The answer for a callAsUser that threw: 503 for a refresh that can wait, else 502. */
export function callFailed(error: unknown): NextResponse {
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
