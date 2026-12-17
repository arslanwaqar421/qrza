import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Self-contained server bundle for the qrza-admin image (SAD section 8.1).
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
};

export default nextConfig;
