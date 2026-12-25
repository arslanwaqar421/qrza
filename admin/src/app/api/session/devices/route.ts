import type { NextRequest, NextResponse } from "next/server";

import { relayAsUser } from "@/lib/server/session";

/** The signed-in user's sessions. The proxy never forwards /auth paths. */
export async function GET(request: NextRequest): Promise<NextResponse> {
  return relayAsUser(request, { method: "GET", path: "/auth/sessions" });
}
