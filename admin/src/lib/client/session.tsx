"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { PageLoading } from "@/components/loading";

import { currentUser, safeNextPath, setSignedOutHandler, type Account } from "./api";
import { leaveTo } from "./leave";

interface SessionState {
  account: Account;
  /** Replace the signed-in user's details, e.g. after editing the profile. */
  setAccount: (account: Account) => void;
}

const SessionContext = createContext<SessionState | null>(null);

/** The signed-in user. Only use inside SessionGate. */
export function useAccount(): Account {
  const state = useContext(SessionContext);
  if (!state) throw new Error("useAccount must be used inside SessionGate");
  return state.account;
}

/** Updates the signed-in user's details shown across the app. Only use inside SessionGate. */
export function useSetAccount(): (account: Account) => void {
  const state = useContext(SessionContext);
  if (!state) throw new Error("useSetAccount must be used inside SessionGate");
  return state.setAccount;
}

type State = { kind: "loading" } | { kind: "ready"; account: Account } | { kind: "failed" };

/**
 * Shows its children only to a signed-in user; anyone else goes to /sign-in.
 * This is for the UI only: the API checks every call itself.
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const setAccount = useCallback((account: Account) => setState({ kind: "ready", account }), []);
  const value = useMemo(
    () => (state.kind === "ready" ? { account: state.account, setAccount } : null),
    [state, setAccount],
  );

  // The session is read once, when the gate mounts. A later 401 from any API
  // call sends the user to sign in, back to whatever page they are on by then.
  useEffect(() => {
    const toSignIn = () => {
      const here = safeNextPath(window.location.pathname + window.location.search);
      leaveTo(`/sign-in?next=${encodeURIComponent(here)}`);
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
  }, []);

  if (state.kind === "loading") {
    return (
      <div className="app">
        <div className="side" />
        <main className="main">
          <div className="page">
            <PageLoading />
          </div>
        </main>
      </div>
    );
  }
  if (state.kind === "failed") {
    return (
      <main className="narrow">
        <p role="alert" className="fail">
          The QRZA API can&apos;t be reached right now. Reload the page to try again.
        </p>
      </main>
    );
  }
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
