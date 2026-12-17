import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "QRZA Admin",
  description: "Workspace administration for QRZA by WAMO Labs",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
