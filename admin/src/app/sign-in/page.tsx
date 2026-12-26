import type { Metadata } from "next";
import { Suspense } from "react";

import { googleSignInEnabled } from "@/lib/server/config";

import { SignInForm } from "./sign-in-form";

export const metadata: Metadata = { title: "Sign in · QRZA Admin" };

export default function SignInPage() {
  return (
    <main className="narrow">
      <span className="mark big" aria-hidden="true">
        Q
      </span>
      <h1>Sign in to QRZA</h1>
      <p className="muted">Split costs with your people and see who owes whom.</p>
      <Suspense>
        <SignInForm google={googleSignInEnabled()} />
      </Suspense>
    </main>
  );
}
