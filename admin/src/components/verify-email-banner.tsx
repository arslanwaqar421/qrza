"use client";

import { useState } from "react";

import { describeError, resendVerification } from "@/lib/client/api";
import { useAccount } from "@/lib/client/session";

/** Asks a signed-in user whose email is not verified yet to verify it. */
export function VerifyEmailBanner() {
  const account = useAccount();
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  if (account.email_verified_at || !account.email) return null;

  async function resend() {
    setState("sending");
    setError(null);
    try {
      await resendVerification();
      setState("sent");
    } catch (caught) {
      setError(describeError(caught));
      setState("idle");
    }
  }

  return (
    <section className="card" aria-label="Email verification">
      <p>Your email address isn&apos;t verified yet. Open the link we emailed you to verify it.</p>
      {state === "sent" ? (
        <p role="status" className="ok">
          A new link is on its way.
        </p>
      ) : (
        <button type="button" className="secondary" onClick={resend} disabled={state === "sending"}>
          {state === "sending" ? "Sending…" : "Resend verification email"}
        </button>
      )}
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
    </section>
  );
}
