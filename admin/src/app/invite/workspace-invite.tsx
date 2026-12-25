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
import { ROLE_LABEL } from "@/lib/client/labels";
import type { InvitationPreview, Workspace } from "@/lib/client/types";

/**
 * The invitation token waits here while the visitor signs in or creates an
 * account, then comes back to this page. It stays in this tab only, never in a
 * URL a server sees, and is removed once the invitation is answered or found
 * unusable.
 */
export const INVITATION_KEY = "qrza.workspaceInvitation";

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

type State =
  | { kind: "loading" }
  | { kind: "no-token" }
  /** ``final``: the API said the invitation can't be used; anything else may pass. */
  | { kind: "unusable"; message: string; final: boolean }
  | { kind: "open"; token: string; preview: InvitationPreview; account: Account | null }
  | { kind: "accepted"; workspace: Workspace }
  | { kind: "declined" };

const NEXT = encodeURIComponent("/invite");

/** What the page shows for a token: the invitation, or why it can't be used. */
async function open(token: string): Promise<State> {
  let preview: InvitationPreview;
  try {
    preview = await publicCall<InvitationPreview>("invitation-preview", { token });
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

/** A workspace invitation, from a shared link or an email invitation's code: preview, then join or decline. */
export function WorkspaceInvite() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [resent, setResent] = useState(false);
  // Only an email invitation needs a verified email; the API says so when it does.
  const [unverified, setUnverified] = useState(false);
  // An email invitation refused while signed in: it may be for another address.
  const [otherAccount, setOtherAccount] = useState(false);
  const token = useRef<string | null | undefined>(undefined);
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
    setOtherAccount(false);
    const body = { token: state.token };
    try {
      let next: State;
      if (accept) {
        const workspace = await api<Workspace>("/invitations/accept", { method: "POST", body });
        next = { kind: "accepted", workspace };
      } else {
        await api("/invitations/reject", { method: "POST", body });
        next = { kind: "declined" };
      }
      forget();
      finished.current = true;
      setState(next);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "invitation_invalid" && state.preview.kind === "email") {
        // The API gives the same answer when the invitation is for another
        // email address, so the token is kept for signing in with that one.
        setOtherAccount(true);
      } else if (caught instanceof ApiError && caught.code === "invitation_invalid") {
        forget();
        finished.current = true;
        setState({ kind: "unusable", message: describeError(caught), final: true });
      } else if (caught instanceof ApiError && caught.status === 401) {
        setState({ ...state, account: null });
      } else {
        if (caught instanceof ApiError && caught.code === "email_unverified") setUnverified(true);
        setError(caught);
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
      setOtherAccount(false);
      setUnverified(false);
      setState({ ...state, account: null });
    } catch (caught) {
      setError(caught);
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
      setError(caught);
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
          This invitation link is incomplete. Open the link you were sent again.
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
            You&apos;ve joined {state.workspace.name}.
          </p>
          <Link className="button" href={`/workspaces/${state.workspace.id}`}>
            Open the workspace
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
  return (
    <>
      <p>
        {preview.inviter_name} invited you to join the <strong>{preview.workspace_name}</strong> workspace on QRZA,
        with the {ROLE_LABEL[preview.role]} role.
      </p>
      <p className="muted">This invitation expires on {localDate(preview.expires_at)}.</p>
      {account === null ? (
        <>
          <p>
            {preview.kind === "email"
              ? "Sign in or create an account with the email address the invitation is for."
              : "Sign in or create an account to join."}
          </p>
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
              Join the workspace
            </button>
            <button type="button" className="secondary" onClick={() => answer(false)} disabled={busy}>
              Decline
            </button>
          </div>
        </>
      )}
      {error !== null && (
        <p role="alert" className="fail">
          {describeError(error)}
        </p>
      )}
      {account !== null && otherAccount && (
        <>
          <p role="alert" className="fail">
            This invitation can&apos;t be used with this account. It may be for another email address: sign in
            with the one it was sent to.
          </p>
          <button type="button" className="secondary" onClick={switchAccount} disabled={busy}>
            Sign out to use another account
          </button>
        </>
      )}
      {account !== null &&
        unverified &&
        (resent ? (
          <p role="status" className="ok">
            A new verification link is on its way. Open it, then come back to this page.
          </p>
        ) : (
          <button type="button" className="secondary" onClick={resend} disabled={busy}>
            Resend verification email
          </button>
        ))}
    </>
  );
}
