"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import {
  AccountClosedError,
  declineRestore,
  describeError,
  finishGoogleSignIn,
  pendingRestore,
  safeNextPath,
  signIn,
  type RestoreOffer,
} from "@/lib/client/api";

import { RestoreAccount } from "./restore-account";

/** What the sign-in page says after a Google sign-in came back (`?google=`). */
const GOOGLE_OUTCOMES: Record<string, string> = {
  account_exists_link_required:
    "An account with this email already exists. Sign in with your password, then link Google on the Account page.",
  email_not_verified: "Google hasn't verified this email address, so it can't be used to sign in.",
  oauth_failed: "Signing in with Google didn't work. Try again.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  service_unavailable: "The service is busy. Try again shortly.",
  api_unreachable: "The QRZA API can't be reached right now.",
  unavailable: "Signing in with Google isn't available right now.",
};

/** What it says after the Account page closed the account (`?closed=`). */
const CLOSED: Record<string, string> = {
  deactivated: "Your account is deactivated. Sign in whenever you like to reactivate it.",
  deletion: "Your account will be deleted in 30 days. Until then you can sign in to cancel.",
};

const EXPIRED = "That took too long. Sign in again.";

export function SignInForm({ google = false }: { google?: boolean }) {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const outcome = params.get("google");
  const [error, setError] = useState<string | null>(() =>
    outcome && Object.hasOwn(GOOGLE_OUTCOMES, outcome) ? GOOGLE_OUTCOMES[outcome] : null,
  );
  const [busy, setBusy] = useState(false);
  const [offer, setOffer] = useState<RestoreOffer | null>(null);
  const closed = params.get("closed");
  const notice = closed && Object.hasOwn(CLOSED, closed) ? CLOSED[closed] : null;

  useEffect(() => {
    // Google's round trip signed in: this same-origin POST ends any session
    // already open here and makes the new one this browser's.
    if (outcome !== "signed_in") return;
    let current = true;
    finishGoogleSignIn().then(
      () => {
        if (current) router.replace(next);
      },
      () => {
        if (current) setError(GOOGLE_OUTCOMES.oauth_failed);
      },
    );
    return () => {
      current = false;
    };
  }, [outcome, next, router]);

  useEffect(() => {
    // Google knows the person, but their account is deactivated or being deleted.
    if (outcome !== "account_closed") return;
    let current = true;
    pendingRestore().then(
      (found) => {
        if (!current) return;
        if (found) setOffer(found);
        else setError(EXPIRED);
      },
      (caught) => {
        if (current) setError(describeError(caught));
      },
    );
    return () => {
      current = false;
    };
  }, [outcome]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await signIn(String(form.get("email") ?? ""), String(form.get("password") ?? ""));
      router.replace(next);
    } catch (caught) {
      if (caught instanceof AccountClosedError) setOffer(caught.offer);
      else setError(describeError(caught));
      setBusy(false);
    }
  }

  if (offer) {
    const back = (message: string | null) => {
      setOffer(null);
      setError(message);
      // Best effort: the offer expires by itself.
      declineRestore(offer).catch(() => {});
    };
    return (
      <RestoreAccount
        offer={offer}
        onRestored={() => router.replace(next)}
        onDecline={() => back(null)}
        onExpired={() => back(EXPIRED)}
      />
    );
  }

  return (
    <>
      {notice && !error && <p role="status">{notice}</p>}
      <form onSubmit={submit} className="stack" aria-label="Sign in">
        <label>
          Email
          <input name="email" type="email" autoComplete="username" required maxLength={254} />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" required maxLength={128} />
        </label>
        {error && (
          <p role="alert" className="fail">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      {google && (
        // A full page load: the server sends the browser on to Google.
        <a
          className="button quiet"
          href={next === "/" ? "/api/session/google" : `/api/session/google?next=${encodeURIComponent(next)}`}
        >
          Continue with Google
        </a>
      )}
      <p>
        <Link href="/forgot-password">Forgot your password?</Link>
      </p>
      <p>
        New to QRZA? <Link href={`/sign-up?next=${encodeURIComponent(next)}`}>Create an account</Link>
      </p>
    </>
  );
}
