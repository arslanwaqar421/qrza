import type { Metadata } from "next";
import { connection } from "next/server";
import { Suspense } from "react";

import { googleSignInEnabled } from "@/lib/server/config";

import { SignInForm } from "./sign-in-form";

export const metadata: Metadata = { title: "Sign in · QRZA Admin" };

export default async function SignInPage() {
  // Read the setting per request: without this the build prerenders its own value
  // into the page's prefetch data, and one image could not serve every environment.
  await connection();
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
