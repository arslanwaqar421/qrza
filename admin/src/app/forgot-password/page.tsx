import type { Metadata } from "next";
import Link from "next/link";

import { ForgotPasswordForm } from "./forgot-password-form";

export const metadata: Metadata = { title: "Forgot password · QRZA Admin" };

export default function ForgotPasswordPage() {
  return (
    <main className="narrow">
      <span className="mark big" aria-hidden="true">
        Q
      </span>
      <h1>Forgot your password?</h1>
      <p className="muted">Enter your account&apos;s email and we&apos;ll send you a link to set a new password.</p>
      <ForgotPasswordForm />
      <p>
        <Link href="/sign-in">Back to sign in</Link>
      </p>
    </main>
  );
}
