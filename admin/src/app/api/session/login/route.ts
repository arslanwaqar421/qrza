import { NextResponse, type NextRequest } from "next/server";

import { callBackend } from "@/lib/server/backend";
import { setTokens, type TokenPair } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { NO_STORE, problem } from "@/lib/server/problem";

const MAX_BODY_BYTES = 4096;

interface SignInBody extends TokenPair {
  user: unknown;
}

/** Sign in: the API's tokens go into httpOnly cookies; the browser gets only the user. */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const raw = await request.text();
  if (raw.length > MAX_BODY_BYTES) return problem(413, "payload_too_large");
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
  if (!upstream.ok) {
    // Pass the API's problem through (invalid_credentials, rate_limited, ...).
    const headers: Record<string, string> = { ...NO_STORE };
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) headers["Retry-After"] = retryAfter;
    headers["Content-Type"] = upstream.headers.get("content-type") ?? "application/problem+json";
    return new NextResponse(await upstream.text(), { status: upstream.status, headers });
  }
  const signedIn = (await upstream.json()) as SignInBody;
  const response = NextResponse.json({ user: signedIn.user }, { headers: NO_STORE });
  setTokens(response, signedIn);
  return response;
}
