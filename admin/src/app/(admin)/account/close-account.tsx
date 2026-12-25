"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type ReactNode } from "react";

import { ConfirmPassword } from "@/components/confirm-password";
import { ErrorText } from "@/components/error-text";
import { api, ApiError, setSignedOutHandler, signOut } from "@/lib/client/api";

const UNSETTLED =
  "You still owe someone, are owed money, or have a payment waiting for an answer. Settle everything in all your workspaces first, then come back.";

/** What to do first, for the refusals that mean something else on other pages. */
const FIRST: Record<string, string> = {
  open_balances: UNSETTLED,
  member_has_open_balances: UNSETTLED,
  last_owner: "You still own a workspace. Hand it over to someone else or archive it first, then come back.",
};

/**
 * One way of leaving QRZA (deactivating or deleting the account): what it does,
 * a button, an inline confirmation, and the password when the API wants a recent
 * sign-in. Once the API has done it the account is signed out everywhere, so the
 * browser goes to the sign-in page, which explains what happened (`?closed=`).
 */
export function CloseAccount({
  title,
  children,
  path,
  open,
  question,
  confirm,
  closed,
}: {
  title: string;
  /** What it does and how to come back. */
  children: ReactNode;
  path: string;
  /** The button that opens the confirmation. */
  open: string;
  question: string;
  /** The button that does it. */
  confirm: string;
  /** What the sign-in page is told. */
  closed: "deactivated" | "deletion";
}) {
  const router = useRouter();
  const [step, setStep] = useState<"idle" | "confirm" | "password">("idle");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second click in the same moment is refused too.
  const inFlight = useRef(false);

  function show(next: typeof step) {
    setError(null);
    setStep(next);
  }

  async function close() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      await api(path, { method: "POST" });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "reauthentication_required") {
        setStep("password");
      } else {
        setError(caught);
        setStep("confirm");
      }
      inFlight.current = false;
      setBusy(false);
      return;
    }
    // Done. Any other call now gets a 401; it must not send the user elsewhere.
    setSignedOutHandler(() => {});
    try {
      await signOut();
    } catch {
      // Every session is already over at the API, so the cookies left here open nothing.
    }
    router.replace(`/sign-in?closed=${closed}`);
  }

  return (
    <section className="stack card danger-zone" aria-label={title}>
      <h2>{title}</h2>
      {children}
      {step === "idle" && (
        <div className="row">
          <button type="button" className="secondary" onClick={() => show("confirm")}>
            {open}
          </button>
        </div>
      )}
      {step === "confirm" && (
        <div className="stack" role="group" aria-label={question}>
          <p>
            <strong>{question}</strong>
          </p>
          <div className="row">
            <button type="button" className="danger" onClick={() => void close()} disabled={busy}>
              {busy ? "Working…" : confirm}
            </button>
            {/* Focus lands on the harmless choice. */}
            <button type="button" className="secondary" autoFocus onClick={() => show("idle")} disabled={busy}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {step === "password" && (
        <>
          <ConfirmPassword
            text="For your security, confirm your password first."
            signOutText="Sign out, sign in again and come back to do this."
            onConfirmed={close}
            onCancel={() => show("idle")}
          />
          <p className="muted">
            No password? Sign out, sign in with Google and come back within five minutes.
          </p>
        </>
      )}
      {error !== null &&
        (error instanceof ApiError && Object.hasOwn(FIRST, error.code) ? (
          <p role="alert" className="fail">
            {FIRST[error.code]}
          </p>
        ) : (
          <ErrorText error={error} />
        ))}
    </section>
  );
}
