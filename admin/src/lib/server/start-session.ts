import { NextResponse, type NextRequest } from "next/server";

import { callBackend } from "./backend";
import { parseTokenPair, setTokens } from "./cookies";
import { API_HEADERS, problem, relay } from "./problem";
import { callAsUser } from "./session";

/**
 * Start a session with an API call that answers with tokens and the user
 * (/auth/login or /auth/register). The tokens go into httpOnly cookies; the
 * browser gets only the user.
 */
export async function startSession(request: NextRequest, path: string, body: string): Promise<NextResponse> {
  let upstream: Response;
  try {
    upstream = await callBackend({ method: "POST", path, body, from: request });
  } catch {
    return problem(502, "api_unreachable");
  }
  // Pass the API's refusal through (invalid_credentials, rate_limited, ...).
  if (!upstream.ok) return relay(upstream, ["content-type", "retry-after"]);

  const signedIn: unknown = await upstream.json().catch(() => null);
  const pair = parseTokenPair(signedIn);
  const user = (signedIn as { user?: unknown } | null)?.user;
  if (!pair || typeof user !== "object" || user === null || Array.isArray(user)) {
    return problem(502, "bad_upstream_response");
  }
  // Signing in over an existing session: revoke the old one at the API (best
  // effort, as sign-out does) so it does not stay alive behind the new cookies.
  try {
    const previous = await callAsUser(request, { method: "POST", path: "/auth/logout" });
    await previous.response?.body?.cancel();
  } catch {
    // The old session's cookies are replaced anyway.
  }
  const response = NextResponse.json({ user }, { headers: API_HEADERS });
  setTokens(response, pair);
  return response;
}

/**
 * The JSON object in a small request body with exactly these string fields, or
 * null. Only the named fields are ever passed on to the API.
 */
export function stringFields<K extends string>(raw: string, names: readonly K[]): Record<K, string> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null;
  const record = parsed as Record<string, unknown>;
  const out = {} as Record<K, string>;
  for (const name of names) {
    const value = record[name];
    if (typeof value !== "string") return null;
    out[name] = value;
  }
  return out;
}
