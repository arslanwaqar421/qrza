import { NextResponse, type NextRequest } from "next/server";

import { generateNonce, pageContentSecurityPolicy } from "@/lib/server/csp";

/**
 * Gives every HTML page a fresh script nonce. Next.js reads the nonce from the
 * Content-Security-Policy request header and puts it on the scripts it renders,
 * so the page's own scripts run and nothing injected does.
 */
export function proxy(request: NextRequest): NextResponse {
  const nonce = generateNonce();
  const policy = pageContentSecurityPolicy(nonce, process.env.NODE_ENV === "development");

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("Content-Security-Policy", policy);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: API routes, build assets and the favicon keep the static policy.
      source: "/((?!api/|_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
