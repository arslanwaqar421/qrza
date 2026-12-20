"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api, ApiError, describeError, resendVerification } from "@/lib/client/api";
import { CURRENCIES } from "@/lib/client/currencies";
import { ROLE_LABEL } from "@/lib/client/labels";
import type { Page, Workspace } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";

export function WorkspaceList() {
  const { load, reload } = useLoad<Page<Workspace>>("/workspaces?limit=200");

  return (
    <section className="stack">
      <h2>Your workspaces</h2>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">You aren&apos;t in any workspace yet. Create one below.</p>
        ) : (
          <ul className="list">
            {load.data.items.map((workspace) => (
              <li key={workspace.id}>
                <Link href={`/workspaces/${workspace.id}`}>{workspace.name}</Link>{" "}
                <span className="muted">
                  {ROLE_LABEL[workspace.role]} · {workspace.base_currency}
                  {workspace.status === "archived" && " · archived"}
                </span>
              </li>
            ))}
          </ul>
        ))}
      {load.state === "ready" && load.data.next_offset !== null && <p className="muted">Showing the first 200.</p>}
      <CreateWorkspace onCreated={reload} />
    </section>
  );
}

function CreateWorkspace({ onCreated }: { onCreated: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>("/workspaces", {
        method: "POST",
        body: {
          name: String(form.get("name") ?? ""),
          description: String(form.get("description") ?? "") || null,
          base_currency: String(form.get("base_currency") ?? "PKR"),
        },
      });
      formElement.reset();
      onCreated();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label="Create workspace">
      <h3>Create a workspace</h3>
      <label>
        Name
        <input name="name" required maxLength={80} />
      </label>
      <label>
        Description
        <input name="description" maxLength={500} />
      </label>
      <label>
        Base currency
        <select name="base_currency" defaultValue="PKR">
          {CURRENCIES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
      {error !== null &&
        (error instanceof ApiError && error.code === "email_not_verified" ? (
          <VerifyToCreate />
        ) : (
          <ErrorText error={error} />
        ))}
      <button type="submit" disabled={busy}>
        {busy ? "Creating…" : "Create workspace"}
      </button>
    </form>
  );
}

/** The API creates organization workspaces only for a verified email address. */
function VerifyToCreate() {
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  async function resend() {
    setState("sending");
    setError(null);
    try {
      await resendVerification();
      setState("sent");
    } catch (caught) {
      setError(describeError(caught));
      setState("idle");
    }
  }

  return (
    <div role="alert" className="stack">
      <p className="fail">
        Verify your email address before creating a workspace. Open the link we emailed you, then try again.
      </p>
      {state === "sent" ? (
        <p role="status" className="ok">
          A new link is on its way.
        </p>
      ) : (
        <button type="button" className="secondary" onClick={resend} disabled={state === "sending"}>
          {state === "sending" ? "Sending…" : "Resend verification email"}
        </button>
      )}
      {error && <p className="fail">{error}</p>}
    </div>
  );
}
