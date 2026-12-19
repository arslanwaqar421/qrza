import type { Metadata } from "next";
import { Suspense } from "react";

import { SignInForm } from "./sign-in-form";

export const metadata: Metadata = { title: "Sign in · QRZA Admin" };

export default function SignInPage() {
  return (
    <main className="narrow">
      <h1>QRZA Admin</h1>
      <p className="muted">Sign in with your QRZA account.</p>
      <Suspense>
        <SignInForm />
      </Suspense>
    </main>
  );
}
