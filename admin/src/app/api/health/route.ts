import { connection, NextResponse } from "next/server";

/**
 * Liveness of the admin server itself, for the image's HEALTHCHECK. It does not
 * check the API, so an API outage does not restart the admin.
 */
export async function GET(): Promise<NextResponse> {
  // Answer from the running server, not from a response prerendered at build time.
  await connection();
  return NextResponse.json({ status: "ok" }, { headers: { "Cache-Control": "no-store" } });
}
