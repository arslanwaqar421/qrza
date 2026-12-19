import type { Metadata } from "next";
import { Suspense } from "react";

import { SignUpForm } from "./sign-up-form";

export const metadata: Metadata = { title: "Create an account · QRZA Admin" };

export default function SignUpPage() {
  return (
    <main className="narrow">
      <h1>Create a QRZA account</h1>
      <Suspense>
        <SignUpForm />
      </Suspense>
    </main>
  );
}
