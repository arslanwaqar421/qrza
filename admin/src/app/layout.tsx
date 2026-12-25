import type { Metadata, Viewport } from "next";
import { cookies } from "next/headers";

import { Overlays } from "@/components/overlays";
import { parseTheme, THEME_COOKIE } from "@/lib/theme";

import { fontVariables } from "./fonts";
import "./globals.css";

export const metadata: Metadata = {
  title: "QRZA Admin",
  description: "Workspace administration for QRZA by WAMO Labs",
};

export const viewport: Viewport = { colorScheme: "light dark" };

// Every page is rendered per request so Next.js can put that request's CSP
// nonce (set by src/proxy.ts) on its scripts. A prerendered shell would carry
// no nonce, and the browser would refuse to run it. `false` lets the root
// layout wait for the request instead of producing a static shell.
export const instant = false;

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Reading the cookies waits for the request too, and the page starts in the chosen colours.
  const theme = parseTheme((await cookies()).get(THEME_COOKIE)?.value);
  return (
    // The switch changes data-theme in the browser, so a later render may differ from the server's.
    <html lang="en" className={fontVariables} data-theme={theme} suppressHydrationWarning>
      <body>
        {children}
        <Overlays />
      </body>
    </html>
  );
}
