"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Loading } from "@/components/loading";
import {
  api,
  ApiError,
  currentUser,
  describeError,
  publicCall,
  resendVerification,
  signOut,
  type Account,
} from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { takeFragmentToken } from "@/lib/client/fragment";

/**
 * The invitation token waits here while the visitor signs in or creates an
 * account, then comes back to this page. It stays in this tab only, never in a
 * URL a server sees, and is removed once the invitation is answered or found
 * unusable.
 */
export const INVITATION_KEY = "qrza.groupInvitation";

const TOKEN = /^[A-Za-z0-9_-]{1,512}$/;

function stored(): string | null {
  try {
    const token = window.sessionStorage.getItem(INVITATION_KEY);
    return token !== null && TOKEN.test(token) ? token : null;
  } catch {
    return null;
  }
}

function store(token: string): void {
  try {
    window.sessionStorage.setItem(INVITATION_KEY, token);
  } catch {
    // Storage is off: the invitation works only without leaving this page.
  }
}

function forget(): void {
  try {
    window.sessionStorage.removeItem(INVITATION_KEY);
  } catch {
    // Nothing was stored.
  }
}

interface Preview {
  group_name: string;
  workspace_name: string;
  inviter_name: string;
  expires_at: string;
}

interface JoinedGroup {
  workspace_id: string;
  group_id: string;
}

type State =
  | { kind: "loading" }
  | { kind: "no-token" }
  | { kind: "unusable"; message: string; final: boolean }
  | { kind: "open"; token: string; preview: Preview; account: Account | null }
  | { kind: "accepted"; preview: Preview; group: JoinedGroup }
  | { kind: "declined" };

const NEXT = encodeURIComponent("/group-invite");

/** What the page shows for a token: the invitation, or why it can't be used. */
async function open(token: string): Promise<State> {
  let preview: Preview;
  try {
    preview = await publicCall<Preview>("group-invitation-preview", { token });
  } catch (caught) {
    const final = caught instanceof ApiError && caught.code === "invitation_invalid";
    if (final) forget();
    return { kind: "unusable", message: describeError(caught), final };
  }
  let account: Account | null = null;
  try {
    account = await currentUser();
  } catch {
    // Treated as signed out: signing in again brings the visitor back here.
  }
  return { kind: "open", token, preview, account };
}

export function GroupInvite() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [resent, setResent] = useState(false);
  // The API said the email still needs verifying (the session's copy may be older).
  const [unverified, setUnverified] = useState(false);
  // The token, once read from the link (undefined until then). Kept here too,
  // so the page works even where sessionStorage is off.
  const token = useRef<string | null | undefined>(undefined);
  // Set once the invitation is answered or gone: nothing to load again.
  const finished = useRef(false);

  // Runs again each time the page is shown: after signing in elsewhere, Next.js
  // brings this page back with its old state, so the session is read again.
  useEffect(() => {
    if (token.current === undefined) {
      const fromLink = takeFragmentToken();
      if (fromLink) store(fromLink);
      token.current = fromLink ?? stored();
    }
    if (finished.current) return;
    const current = token.current ?? stored();
    let cancelled = false;
    void (current ? open(current) : Promise.resolve<State>({ kind: "no-token" })).then((next) => {
      if (cancelled) return;
      if (next.kind === "unusable" && next.final) finished.current = true;
      setState(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  async function answer(accept: boolean) {
    if (state.kind !== "open") return;
    setBusy(true);
    setError(null);
    try {
      const group = await api<JoinedGroup>(`/group-invitations/${accept ? "accept" : "reject"}`, {
        method: "POST",
        body: { token: state.token },
      });
      forget();
      finished.current = true;
      setState(accept ? { kind: "accepted", preview: state.preview, group } : { kind: "declined" });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "invitation_invalid") {
        forget();
        finished.current = true;
        setState({ kind: "unusable", message: describeError(caught), final: true });
      } else if (caught instanceof ApiError && caught.status === 401) {
        setState({ ...state, account: null });
      } else {
        if (caught instanceof ApiError && caught.code === "email_not_verified") setUnverified(true);
        setError(caught instanceof Error ? caught : new Error(String(caught)));
      }
    } finally {
      setBusy(false);
    }
  }

  async function switchAccount() {
    if (state.kind !== "open") return;
    setBusy(true);
    setError(null);
    try {
      await signOut();
      setUnverified(false);
      setState({ ...state, account: null });
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error(String(caught)));
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setBusy(true);
    setError(null);
    try {
      await resendVerification();
      setResent(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error(String(caught)));
    } finally {
      setBusy(false);
    }
  }

  switch (state.kind) {
    case "loading":
      return <Loading />;
    case "no-token":
      return (
        <p role="alert" className="fail">
          This invitation link is incomplete. Open the link from your email again.
        </p>
      );
    case "unusable":
      return (
        <p role="alert" className="fail">
          {state.message}
        </p>
      );
    case "accepted":
      return (
        <>
          <p role="status" className="ok">
            You&apos;ve joined {state.preview.group_name} in {state.preview.workspace_name}.
          </p>
          <p className="muted">See what you owe, add expenses and settle up. You&apos;ll find it on your home page too.</p>
          <Link className="button" href={`/workspaces/${state.group.workspace_id}/groups/${state.group.group_id}`}>
            Open the group
          </Link>
        </>
      );
    case "declined":
      return (
        <p role="status" className="ok">
          You declined the invitation.
        </p>
      );
  }

  const { preview, account } = state;
  const code = error instanceof ApiError ? error.code : null;
  const needsVerifying = account !== null && (unverified || !account.email_verified_at);
  return (
    <>
      <p>
        {preview.inviter_name} invited you to join <strong>{preview.group_name}</strong> in the{" "}
        {preview.workspace_name} workspace on QRZA.
      </p>
      <p className="muted">This invitation expires on {localDate(preview.expires_at)}.</p>
      {account === null ? (
        <>
          <p>Sign in or create an account with the email address the invitation was sent to.</p>
          <Link className="button" href={`/sign-in?next=${NEXT}`}>
            Sign in
          </Link>
          <Link className="button quiet" href={`/sign-up?next=${NEXT}`}>
            Create an account
          </Link>
        </>
      ) : (
        <>
          <p className="muted">
            Signed in as {account.display_name}
            {account.email ? ` (${account.email})` : ""}.
          </p>
          <div className="row">
            <button type="button" onClick={() => answer(true)} disabled={busy}>
              Join the group
            </button>
            <button type="button" className="secondary" onClick={() => answer(false)} disabled={busy}>
              Decline
            </button>
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="fail">
          {describeError(error)}
        </p>
      )}
      {needsVerifying && !error && (
        <p className="muted">
          Verify your email address before joining: open the link we emailed you, then come back to this page.
        </p>
      )}
      {needsVerifying &&
        (resent ? (
          <p role="status" className="ok">
            A new verification link is on its way. Open it, then come back to this page.
          </p>
        ) : (
          <button type="button" className="secondary" onClick={resend} disabled={busy}>
            Resend verification email
          </button>
        ))}
      {code === "invitation_email_mismatch" && (
        <button type="button" className="secondary" onClick={switchAccount} disabled={busy}>
          Sign out to use another account
        </button>
      )}
    </>
  );
}
