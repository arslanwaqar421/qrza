"use client";

import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { currentUser, safeNextPath, setSignedOutHandler, type Account } from "./api";

const SessionContext = createContext<Account | null>(null);

/** The signed-in user. Only use inside SessionGate. */
export function useAccount(): Account {
  const account = useContext(SessionContext);
  if (!account) throw new Error("useAccount must be used inside SessionGate");
  return account;
}

type State = { kind: "loading" } | { kind: "ready"; account: Account } | { kind: "failed" };

/**
 * Shows its children only to a signed-in user; anyone else goes to /sign-in.
 * This is for the UI only: the API checks every call itself.
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [state, setState] = useState<State>({ kind: "loading" });

  // The session is read once, when the gate mounts. A later 401 from any API
  // call sends the user to sign in, back to whatever page they are on by then.
  useEffect(() => {
    const toSignIn = () => {
      const here = safeNextPath(window.location.pathname + window.location.search);
      router.replace(`/sign-in?next=${encodeURIComponent(here)}`);
    };
    setSignedOutHandler(toSignIn);
    let cancelled = false;
    currentUser()
      .then((account) => {
        if (cancelled) return;
        if (account) setState({ kind: "ready", account });
        else toSignIn();
      })
      .catch(() => {
        if (!cancelled) setState({ kind: "failed" });
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  if (state.kind === "loading") return <p className="muted">Loading…</p>;
  if (state.kind === "failed") {
    return (
      <p role="alert" className="fail">
        The QRZA API can&apos;t be reached right now. Reload the page to try again.
      </p>
    );
  }
  return <SessionContext.Provider value={state.account}>{children}</SessionContext.Provider>;
}
