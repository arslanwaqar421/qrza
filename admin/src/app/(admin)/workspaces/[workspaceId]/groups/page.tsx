"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Icon } from "@/components/icon";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { PageHead } from "@/components/page-head";
import { Picture } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { canCreateGroup, canOversee } from "@/lib/client/permissions";
import type { Group } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

export default function GroupsPage() {
  const { workspace } = useWorkspace();
  const [wantsOversight, setOversight] = useState(false);
  // Never ask for oversight once the Owner has turned it off.
  const oversight = wantsOversight && workspace.oversight_enabled && canOversee(workspace);
  const query = oversight ? "&oversight=true" : "";
  const list = useCursorList<Group>(`/workspaces/${workspace.id}/groups?limit=100${query}`);
  const { load, reload, items } = list;
  const base = `/workspaces/${workspace.id}/groups`;
  const [creating, setCreating] = useState(false);

  return (
    <section className="stack">
      <PageHead title="Groups">
        {canCreateGroup(workspace) && (
          <button type="button" onClick={() => setCreating(true)}>
            New group
          </button>
        )}
      </PageHead>
      {creating && (
        <Modal title="New group" onClose={() => setCreating(false)}>
          <CreateGroup
            onCreated={() => {
              setCreating(false);
              dialogs.toast("Group created");
              reload();
            }}
          />
        </Modal>
      )}
      {canOversee(workspace) &&
        (workspace.oversight_enabled ? (
          <label className="row">
            <input type="checkbox" checked={oversight} onChange={(e) => setOversight(e.target.checked)} />
            Show every group in the workspace, not just mine (each view is recorded in the audit log)
          </label>
        ) : (
          <p className="muted">
            Oversight is off, so you see only the groups you take part in.
            {workspace.role === "owner" && workspace.type === "organization" && " You can turn it on in Settings."}
          </p>
        ))}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" &&
        (items.length === 0 ? (
          <p className="muted">No groups yet. A group is a trip, a flat or anything else you share costs for.</p>
        ) : (
          <ul className="list">
            {items.map((group) => (
              <li key={group.id} className="line">
                <Picture name={group.name} id={group.image_id} kind="group" size={2.75} />
                <span className="grow">
                  <Link className="title cover" href={`${base}/${group.id}${oversight ? "?view=oversight" : ""}`}>
                    {group.name}
                  </Link>
                  <GroupNote group={group} />
                </span>
                <span className="muted">
                  <Icon name="next" size={20} />
                </span>
              </li>
            ))}
          </ul>
        ))}
      <ShowMore list={list} />
    </section>
  );
}

/** What to know about a group before opening it. */
function GroupNote({ group }: { group: Group }) {
  const status = [group.is_manager && "You manage it", group.status === "archived" && "Archived"].filter(Boolean);
  return (
    <>
      {group.description && <span className="sub">{group.description}</span>}
      {status.length > 0 && <span className="sub">{status.join(", ")}</span>}
    </>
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
    <form onSubmit={submit} className="stack" aria-label="Create group">
      <label>
        Name
        <input name="name" required maxLength={80} />
      </label>
      <label>
        What it is for (optional)
        <input name="description" maxLength={500} />
      </label>
      {error !== null && <ErrorText error={error} />}
      <div className="end-row">
        <button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create group"}
        </button>
      </div>
    </form>
  );
}
