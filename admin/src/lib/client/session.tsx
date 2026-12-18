"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { currentUser, setSignedOutHandler, type Account } from "./api";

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
  const pathname = usePathname();
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const toSignIn = () => router.replace(`/sign-in?next=${encodeURIComponent(pathname)}`);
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
  }, [router, pathname]);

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
