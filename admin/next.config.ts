import type { NextConfig } from "next";

import { STATIC_CONTENT_SECURITY_POLICY } from "./src/lib/server/csp";

const isDev = process.env.NODE_ENV !== "production";

// The browser only ever talks to this origin: API calls go through /api/bff on
// the admin server, which holds the session. HTML pages get a per-request nonce
// policy from src/proxy.ts instead; this strict one covers everything else.
const securityHeaders = [
  { key: "Content-Security-Policy", value: STATIC_CONTENT_SECURITY_POLICY },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "same-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  ...(isDev ? [] : [{ key: "Strict-Transport-Security", value: "max-age=63072000" }]),
];

const nextConfig: NextConfig = {
  // Self-contained server bundle for the qrza-admin image (SAD section 8.1).
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
