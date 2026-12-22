"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api, ApiError, signIn } from "@/lib/client/api";
import { useAccount } from "@/lib/client/session";
import type { RevealedAccount } from "@/lib/client/types";

/** How long a revealed number stays on screen before it is hidden again. */
export const REVEAL_SHOWN_MS = 60_000;

/**
 * A "Show full number" button for one payment account. The answer lives only
 * in this component's state: never stored, logged or cached, and hidden again
 * after a minute, on "Hide", or when the screen goes away. The API limits
 * reveals (reveal_rate_limited) and its refusal is shown as is.
 *
 * ``ownAccount`` reveals need a recent sign-in: on reauthentication_required
 * the user confirms their password, which starts a fresh session, and the
 * reveal is tried again.
 */
export function RevealNumber({ path, label, ownAccount = false }: { path: string; label: string; ownAccount?: boolean }) {
  const [revealed, setRevealed] = useState<RevealedAccount | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [needsPassword, setNeedsPassword] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (revealed === null) return;
    const timer = setTimeout(() => setRevealed(null), REVEAL_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [revealed]);

  async function reveal() {
    setBusy(true);
    setError(null);
    try {
      setRevealed(await api<RevealedAccount>(path, { method: "POST" }));
      setNeedsPassword(false);
    } catch (caught) {
      if (ownAccount && caught instanceof ApiError && caught.code === "reauthentication_required") {
        setNeedsPassword(true);
      } else {
        setError(caught);
      }
    } finally {
      setBusy(false);
    }
  }

  if (revealed !== null) {
    return (
      <div className="stack">
        <dl className="facts" aria-label={`Full number of ${label}`}>
          <dt>Account number</dt>
          <dd>
            <code>{revealed.account_number}</code>
          </dd>
          {revealed.iban !== null && (
            <>
              <dt>IBAN</dt>
              <dd>
                <code>{revealed.iban}</code>
              </dd>
            </>
          )}
        </dl>
        <div className="row">
          <button type="button" className="secondary" onClick={() => setRevealed(null)}>
            Hide
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="stack">
      {needsPassword ? (
        <ConfirmPassword onConfirmed={reveal} onCancel={() => setNeedsPassword(false)} />
      ) : (
        <div className="row">
          <button
            type="button"
            className="secondary"
            onClick={() => void reveal()}
            disabled={busy}
            aria-label={`Show full number of ${label}`}
          >
            Show full number
          </button>
        </div>
      )}
      {error !== null && <ErrorText error={error} />}
    </div>
  );
}

/** Sign in again with the password, so the API sees a recent sign-in on this session. */
function ConfirmPassword({ onConfirmed, onCancel }: { onConfirmed: () => Promise<void>; onCancel: () => void }) {
  const account = useAccount();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second submit in the same moment is refused too.
  const inFlight = useRef(false);

  if (account.email === null) {
    return (
      <p role="alert" className="fail">
        Sign out and sign in again to see the full number.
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
    // Busy until the reveal settles: a second Confirm would sign in again,
    // ending the fresh sign-in, and spend another reveal.
    try {
      await onConfirmed();
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Confirm your password">
      <p className="muted">For your security, confirm your password to see the full number.</p>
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
