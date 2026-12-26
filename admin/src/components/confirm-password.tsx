"use client";

import { useRef, useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { signIn } from "@/lib/client/api";
import { useAccount } from "@/lib/client/session";

/**
 * Sign in again with the password, so the API sees a recent sign-in on this
 * session. ``text`` says why; ``signOutText`` is shown instead when the account
 * has no email to sign in with.
 */
export function ConfirmPassword({
  text,
  signOutText,
  onConfirmed,
  onCancel,
}: {
  text: string;
  signOutText: string;
  onConfirmed: () => Promise<void>;
  onCancel: () => void;
}) {
  const account = useAccount();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second submit in the same moment is refused too.
  const inFlight = useRef(false);

  if (account.email === null) {
    return (
      <p role="alert" className="fail">
        {signOutText}
      </p>
    );
  }
  const email = account.email;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = String(new FormData(event.currentTarget).get("password") ?? "");
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      await signIn(email, password);
    } catch (caught) {
      setError(caught);
      inFlight.current = false;
      setBusy(false);
      return;
    }
    // Busy until the follow-up settles: a second Confirm would sign in again,
    // ending the fresh sign-in, and repeat the action.
    try {
      await onConfirmed();
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Confirm your password">
      <p className="muted">{text}</p>
      <label>
        Password
        <input name="password" type="password" required autoComplete="current-password" />
      </label>
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy}>
          Confirm
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
