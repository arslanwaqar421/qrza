"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { GroupContext, useGroup } from "@/lib/client/group";
import { canOversee } from "@/lib/client/permissions";
import type { Group } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function GroupView() {
  const { workspace } = useWorkspace();
  const { groupId } = useParams<{ groupId: string }>();
  const oversight = useSearchParams().get("view") === "oversight" && canOversee(workspace);
  const readQuery = oversight ? "?oversight=true" : "";
  const valid = UUID.test(groupId);
  const { load, reload } = useLoad<Group>(
    valid ? `/workspaces/${workspace.id}/groups/${groupId}${readQuery}` : null,
  );

  if (!valid) return <p className="fail">That group doesn&apos;t exist.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;

  const group = load.data;
  return (
    <GroupContext.Provider value={{ group, oversight, readQuery, reload }}>
      <section className="stack">
        <p>
          <Link href={`/workspaces/${workspace.id}/groups`}>All groups</Link>
        </p>
        <h2>
          {group.name}
          {group.status === "archived" && <span className="muted"> (archived)</span>}
        </h2>
        {oversight && <p className="muted">You&apos;re viewing this group as a workspace admin. It is read-only here.</p>}
        <GroupDetails />
      </section>
    </GroupContext.Provider>
  );
}

/** True when the current user may change the group (never through oversight). */
export function useCanManageGroup(): boolean {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  return !oversight && group.is_manager && group.status === "active" && workspace.status === "active";
}

function GroupDetails() {
  const { workspace } = useWorkspace();
  const { group, reload } = useGroup();
  const manage = useCanManageGroup();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (!manage) {
    return group.description ? <p>{group.description}</p> : null;
  }

  const url = `/workspaces/${workspace.id}/groups/${group.id}`;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next = {
      name: String(form.get("name") ?? ""),
      description: String(form.get("description") ?? "") || null,
    };
    const changes = Object.fromEntries(
      Object.entries(next).filter(([key, value]) => group[key as keyof typeof next] !== value),
    );
    if (Object.keys(changes).length === 0) return;
    await run(() => api<Group>(url, { method: "PATCH", body: changes }));
  }

  async function archive() {
    if (!window.confirm(`Archive ${group.name}? It becomes read-only.`)) return;
    await run(() => api<Group>(`${url}/archive`, { method: "POST" }));
  }

  async function run(call: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await call();
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} className="stack" aria-label="Group details">
      <label>
        Name
        <input name="name" required maxLength={80} defaultValue={group.name} />
      </label>
      <label>
        Description
        <textarea name="description" maxLength={500} rows={2} defaultValue={group.description ?? ""} />
      </label>
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy}>
          Save changes
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={archive}>
          Archive group
        </button>
      </div>
    </form>
  );
}
