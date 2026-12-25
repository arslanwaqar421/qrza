import type { Metadata } from "next";

import { ResetPasswordForm } from "./reset-password-form";

export const metadata: Metadata = { title: "Set a new password · QRZA Admin" };

export default function ResetPasswordPage() {
  return (
    <main className="narrow">
      <span className="mark big" aria-hidden="true">
        Q
      </span>
      <h1>Set a new password</h1>
      <ResetPasswordForm />
    </main>
  );
}
