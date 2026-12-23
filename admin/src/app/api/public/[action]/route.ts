import type { NextRequest, NextResponse } from "next/server";

import { callBackend } from "@/lib/server/backend";
import { readBodyText } from "@/lib/server/body";
import { clearTokens } from "@/lib/server/cookies";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem, relay } from "@/lib/server/problem";
import { stringFields } from "@/lib/server/start-session";

const MAX_BODY_BYTES = 4096;

/**
 * The API calls a visitor makes from a mailed link or the sign-in page, with no
 * session. Each takes its token or email in the POST body (never the URL, so it
 * stays out of access logs), and only the listed fields are passed on.
 */
const ACTIONS = {
  "verify-email": { path: "/auth/email/verify", fields: ["token"] },
  "forgot-password": { path: "/auth/password/forgot", fields: ["email"] },
  "reset-password": { path: "/auth/password/reset", fields: ["token", "new_password"] },
  "group-invitation-preview": { path: "/group-invitations/preview", fields: ["token"] },
  "invitation-preview": { path: "/invitations/preview", fields: ["token"] },
} as const satisfies Record<string, { path: string; fields: readonly string[] }>;

type Action = keyof typeof ACTIONS;

type Context = { params: Promise<{ action: string }> };

export async function POST(request: NextRequest, context: Context): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const { action } = await context.params;
  if (!Object.hasOwn(ACTIONS, action)) return problem(404, "not_found");
  const { path, fields } = ACTIONS[action as Action];

  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return problem(415, "unsupported_media_type");
  }
  const raw = await readBodyText(request, MAX_BODY_BYTES);
  if (raw === null) return problem(413, "payload_too_large");
  const body = stringFields(raw, fields);
  if (!body) return problem(422, "validation_failed");

  let upstream: Response;
  try {
    upstream = await callBackend({ method: "POST", path, body: JSON.stringify(body), from: request });
  } catch {
    return problem(502, "api_unreachable");
  }
  let response: NextResponse;
  try {
    response = await relay(upstream, ["content-type", "retry-after"]);
  } catch {
    return problem(502, "api_unreachable");
  }
  // A new password ends every session at the API; drop this browser's cookies too.
  if (action === "reset-password" && upstream.ok) clearTokens(response);
  return response;
}
