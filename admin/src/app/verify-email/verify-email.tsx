"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { describeError, publicCall } from "@/lib/client/api";
import { takeFragmentToken } from "@/lib/client/fragment";

type State =
  | { kind: "working" }
  | { kind: "verified" }
  | { kind: "no-token" }
  | { kind: "failed"; message: string };

export function VerifyEmail() {
  const [state, setState] = useState<State>({ kind: "working" });
  // The token is used once per page load, even when an effect runs twice.
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = takeFragmentToken();
    const outcome: Promise<State> = token
      ? publicCall("verify-email", { token }).then(
          () => ({ kind: "verified" }),
          (caught: unknown) => ({ kind: "failed", message: describeError(caught) }),
        )
      : Promise.resolve({ kind: "no-token" });
    void outcome.then(setState);
  }, []);

  switch (state.kind) {
    case "working":
      return <p className="muted">Verifying…</p>;
    case "verified":
      return (
        <>
          <p role="status" className="ok">
            Your email address is verified.
          </p>
          <Link className="button" href="/">
            Continue to QRZA Admin
          </Link>
        </>
      );
    case "no-token":
      return (
        <p role="alert" className="fail">
          This link is incomplete. Open the link from your email again.
        </p>
      );
    case "failed":
      return (
        <>
          <p role="alert" className="fail">
            {state.message}
          </p>
          <p className="muted">
            Signed in? You can ask for a new link from the banner at the top of <Link href="/">QRZA Admin</Link>.
          </p>
        </>
      );
  }
}
