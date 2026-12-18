import { NextResponse, type NextRequest } from "next/server";

import { readBodyText } from "@/lib/server/body";
import { callBackend } from "@/lib/server/backend";
import { parseTokenPair, setTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { API_HEADERS, problem, relay } from "@/lib/server/problem";
import { callAsUser } from "@/lib/server/session";

const MAX_BODY_BYTES = 4096;

/** Sign in: the API's tokens go into httpOnly cookies; the browser gets only the user. */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const raw = await readBodyText(request, MAX_BODY_BYTES);
  if (raw === null) return problem(413, "payload_too_large");
  let email: unknown;
  let password: unknown;
  try {
    ({ email, password } = JSON.parse(raw) as { email?: unknown; password?: unknown });
  } catch {
    return problem(400, "bad_request");
  }
  if (typeof email !== "string" || typeof password !== "string") {
    return problem(422, "validation_failed");
  }

  let upstream: Response;
  try {
    upstream = await callBackend({
      method: "POST",
      path: "/auth/login",
      body: JSON.stringify({ email, password }),
      from: request,
    });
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
