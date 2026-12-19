"use client";

import { useState, type FormEvent } from "react";

import { describeError, publicCall } from "@/lib/client/api";

export function ForgotPasswordForm() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = String(new FormData(event.currentTarget).get("email") ?? "");
    setBusy(true);
    setError(null);
    try {
      await publicCall("forgot-password", { email });
      setSent(true);
    } catch (caught) {
      setError(describeError(caught));
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    // The same answer whether or not the address has an account.
    return (
      <p role="status" className="ok">
        If an account uses that email, a link to reset its password is on its way. The link works once and
        expires soon.
      </p>
    );
  }
  return (
    <form onSubmit={submit} className="stack" aria-label="Forgot password">
      <label>
        Email
        <input name="email" type="email" autoComplete="username" required maxLength={254} />
      </label>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Sending…" : "Send reset link"}
      </button>
    </form>
  );
}
