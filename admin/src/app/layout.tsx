import type { Metadata } from "next";
import { connection } from "next/server";

import "./globals.css";

export const metadata: Metadata = {
  title: "QRZA Admin",
  description: "Workspace administration for QRZA by WAMO Labs",
};

// Every page is rendered per request so Next.js can put that request's CSP
// nonce (set by src/proxy.ts) on its scripts. A prerendered shell would carry
// no nonce, and the browser would refuse to run it. `false` lets the root
// layout wait for the request instead of producing a static shell.
export const instant = false;

export default async function RootLayout({ children }: LayoutProps<"/">) {
  await connection();
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
