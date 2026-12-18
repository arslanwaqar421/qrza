import type { NextRequest } from "next/server";

import { callBackend, type BackendCall } from "./backend";
import { readTokens, type TokenPair } from "./cookies";
import { refreshOnce } from "./refresh";

export interface SessionCallResult {
  /** The API's answer, or null when there is no usable session. */
  response: Response | null;
  /** New tokens to store, when the call had to refresh. */
  refreshed?: TokenPair;
  /** True when the session is gone and its cookies should be cleared. */
  signedOut: boolean;
}

async function exchange(
  refreshToken: string,
  from: NextRequest,
): Promise<{ ok: true; pair: TokenPair } | { ok: false }> {
  const response = await callBackend({
    method: "POST",
    path: "/auth/refresh",
    body: JSON.stringify({ refresh_token: refreshToken }),
    from,
  });
  if (!response.ok) return { ok: false };
  const pair = (await response.json()) as TokenPair;
  if (typeof pair.access_token !== "string" || typeof pair.refresh_token !== "string") {
    return { ok: false };
  }
  return { ok: true, pair };
}

/**
 * Make an API call as the signed-in user. Refreshes the access token (once)
 * when its cookie has expired or the API answers 401, and reports the new pair
 * so the route can store it.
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
    if (!(await refreshNow())) return { response: null, signedOut: true };
    response = await callBackend({ ...call, accessToken: refreshed!.access_token, from: request });
  }
  if (response.status === 401) return { response: null, signedOut: true };
  return { response, refreshed, signedOut: false };
}
