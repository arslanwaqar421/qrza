"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Loading } from "@/components/loading";
import { ApiError, describeError, publicCall } from "@/lib/client/api";
import { takeFragmentToken } from "@/lib/client/fragment";
import { PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH } from "@/lib/client/passwords";


type State = { kind: "reading" } | { kind: "ready"; token: string } | { kind: "no-token" } | { kind: "done" };

export function ResetPasswordForm() {
  const [state, setState] = useState<State>({ kind: "reading" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const read = useRef(false);

  useEffect(() => {
    if (read.current) return;
    read.current = true;
    const token = takeFragmentToken();
    setState(token ? { kind: "ready", token } : { kind: "no-token" });
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (state.kind !== "ready") return;
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password") ?? "");
    if (password !== String(form.get("confirm") ?? "")) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await publicCall("reset-password", { token: state.token, new_password: password });
      setState({ kind: "done" });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "token_invalid") setState({ kind: "no-token" });
      setError(describeError(caught));
    } finally {
      setBusy(false);
    }
  }

  if (state.kind === "reading") return <Loading />;
  if (state.kind === "done") {
    return (
      <>
        <p role="status" className="ok">
          Your password is changed. You&apos;ve been signed out everywhere.
        </p>
        <Link className="button" href="/sign-in">
          Sign in with your new password
        </Link>
      </>
    );
  }
  if (state.kind === "no-token") {
    return (
      <>
        <p role="alert" className="fail">
          {error ?? "This link is incomplete. Open the link from your email again."}
        </p>
        <Link className="button" href="/forgot-password">
          Ask for a new link
        </Link>
      </>
    );
  }
  return (
    <form onSubmit={submit} className="stack" aria-label="Set a new password">
      <label>
        New password
        <input
          name="password"
          type="password"
          autoComplete="new-password"
          required
          minLength={PASSWORD_MIN_LENGTH}
          maxLength={PASSWORD_MAX_LENGTH}
        />
      </label>
      <label>
        Repeat new password
        <input
          name="confirm"
          type="password"
          autoComplete="new-password"
          required
          minLength={PASSWORD_MIN_LENGTH}
          maxLength={PASSWORD_MAX_LENGTH}
        />
      </label>
      <p className="muted">At least {PASSWORD_MIN_LENGTH} characters.</p>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Saving…" : "Set new password"}
      </button>
    </form>
  );
}
