"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { canCreateGroup, canOversee } from "@/lib/client/permissions";
import type { Group, Page } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

export default function GroupsPage() {
  const { workspace } = useWorkspace();
  const [oversight, setOversight] = useState(false);
  const query = oversight ? "&oversight=true" : "";
  const { load, reload } = useLoad<Page<Group>>(`/workspaces/${workspace.id}/groups?limit=200${query}`);
  const base = `/workspaces/${workspace.id}/groups`;

  return (
    <section className="stack">
      {canOversee(workspace) && (
        <label className="row">
          <input type="checkbox" checked={oversight} onChange={(e) => setOversight(e.target.checked)} />
          Show every group in the workspace, not just mine
        </label>
      )}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">No groups yet.</p>
        ) : (
          <ul className="list">
            {load.data.items.map((group) => (
              <li key={group.id}>
                <Link href={`${base}/${group.id}${oversight ? "?view=oversight" : ""}`}>{group.name}</Link>
                {group.status === "archived" && <span className="muted"> · archived</span>}
                {group.is_manager && <span className="muted"> · you manage it</span>}
              </li>
            ))}
          </ul>
        ))}
      {load.state === "ready" && load.data.next_offset !== null && <p className="muted">Showing the first 200.</p>}
      {canCreateGroup(workspace) && <CreateGroup onCreated={reload} />}
    </section>
  );
}

function CreateGroup({ onCreated }: { onCreated: () => void }) {
  const { workspace } = useWorkspace();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setBusy(true);
    setError(null);
    try {
      await api<Group>(`/workspaces/${workspace.id}/groups`, {
        method: "POST",
        body: {
          name: String(form.get("name") ?? ""),
          description: String(form.get("description") ?? "") || null,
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
    <form onSubmit={submit} className="stack card" aria-label="Create group">
      <h2>Create a group</h2>
      <label>
        Name
        <input name="name" required maxLength={80} />
      </label>
      <label>
        Description
        <textarea name="description" maxLength={500} rows={2} />
      </label>
      {error !== null && <ErrorText error={error} />}
      <button type="submit" disabled={busy}>
        {busy ? "Creating…" : "Create group"}
      </button>
    </form>
  );
}
