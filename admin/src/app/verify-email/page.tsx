import type { Metadata } from "next";

import { VerifyEmail } from "./verify-email";

export const metadata: Metadata = { title: "Verify email · QRZA Admin" };

export default function VerifyEmailPage() {
  return (
    <main className="narrow">
      <h1>Verify your email</h1>
      <VerifyEmail />
    </main>
  );
}
