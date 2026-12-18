import type { NextRequest, NextResponse } from "next/server";

import { readBodyText } from "@/lib/server/body";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem } from "@/lib/server/problem";
import { startSession, stringFields } from "@/lib/server/start-session";

const MAX_BODY_BYTES = 4096;

/** Create an account and sign in: tokens go into httpOnly cookies, as for sign-in. */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const raw = await readBodyText(request, MAX_BODY_BYTES);
  if (raw === null) return problem(413, "payload_too_large");
  const fields = stringFields(raw, ["email", "password", "display_name"]);
  if (!fields) return problem(422, "validation_failed");
  return startSession(request, "/auth/register", JSON.stringify(fields));
}
