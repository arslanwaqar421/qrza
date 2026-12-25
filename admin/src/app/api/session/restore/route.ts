import { NextResponse, type NextRequest } from "next/server";

import { readBodyText } from "@/lib/server/body";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { API_HEADERS, problem } from "@/lib/server/problem";
import { clearRestore, isRestorable, isTicket, readRestore, RESTORE_PATH } from "@/lib/server/restore";
import { startSession, stringFields } from "@/lib/server/start-session";

const MAX_BODY_BYTES = 4096;

/** What a Google sign-in left to restore, without its ticket. */
export async function GET(request: NextRequest): Promise<NextResponse> {
  const saved = readRestore(request);
  if (!saved) return problem(404, "not_found");
  return NextResponse.json({ kind: saved.kind, deletion_at: saved.deletionAt }, { headers: API_HEADERS });
}

/**
 * Bring the account back and sign in: with the ticket in the body (after a
 * password sign-in), or with no body, the one a Google sign-in left in its cookie.
 */
export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const raw = await readBodyText(request, MAX_BODY_BYTES);
  if (raw === null) return problem(413, "payload_too_large");
  let restore: { kind: string; ticket: string } | null;
  if (raw === "") {
    restore = readRestore(request);
    if (!restore) return problem(410, "token_invalid");
  } else {
    restore = stringFields(raw, ["kind", "ticket"]);
  }
  if (!restore || !isRestorable(restore.kind) || !isTicket(restore.ticket)) {
    return problem(422, "validation_failed");
  }
  const response = await startSession(
    request,
    RESTORE_PATH[restore.kind],
    JSON.stringify({ ticket: restore.ticket }),
  );
  // Kept for another try only when the ticket was not looked at (busy, unreachable).
  if (response.ok || response.status === 410) clearRestore(response);
  return response;
}

/** "Not now": forget the ticket a Google sign-in left. */
export async function DELETE(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const response = new NextResponse(null, { status: 204, headers: API_HEADERS });
  clearRestore(response);
  return response;
}
