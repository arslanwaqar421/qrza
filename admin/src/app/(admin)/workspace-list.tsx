"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { CURRENCIES } from "@/lib/client/currencies";
import type { Page, Workspace } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";

const ROLE_LABEL = { owner: "Owner", admin: "Admin", member: "Member", viewer: "Viewer" } as const;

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
        <textarea name="description" maxLength={500} rows={2} />
      </label>
      <label>
        Base currency
        <select name="base_currency" defaultValue="PKR">
          {CURRENCIES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
      {error !== null && <ErrorText error={error} />}
      <button type="submit" disabled={busy}>
        {busy ? "Creating…" : "Create workspace"}
      </button>
    </form>
  );
}
