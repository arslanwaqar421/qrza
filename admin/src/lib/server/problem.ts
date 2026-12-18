import { NextResponse } from "next/server";

/** Same Cache-Control the API sends with tokens: nothing here is ever cached. */
export const NO_STORE = { "Cache-Control": "no-store", Pragma: "no-cache" };

/** An RFC 9457 problem response, in the API's own shape, from the admin server. */
export function problem(status: number, code: string, detail?: string): NextResponse {
  return NextResponse.json(
    { type: "about:blank", status, code, ...(detail ? { detail } : {}) },
    { status, headers: { ...NO_STORE, "Content-Type": "application/problem+json" } },
  );
}
