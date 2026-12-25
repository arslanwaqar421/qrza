import type { NextRequest, NextResponse } from "next/server";

import { isUuid } from "@/lib/client/ids";
import { isSameOriginWrite } from "@/lib/server/csrf";
import { problem } from "@/lib/server/problem";
import { relayAsUser } from "@/lib/server/session";

type Context = { params: Promise<{ id: string }> };

/** Sign out one of the user's sessions. */
export async function DELETE(request: NextRequest, context: Context): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const { id } = await context.params;
  // Only a UUID goes into the API path.
  if (!isUuid(id)) return problem(404, "not_found");
  return relayAsUser(request, { method: "DELETE", path: `/auth/sessions/${id}` });
}
