"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { useCanManageGroup, useGroup } from "@/lib/client/group";
import { useAccount } from "@/lib/client/session";
import type { DirectoryEntry, Page, Participant, WorkspaceRole } from "@/lib/client/types";
import { useLoad, type Load } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const ROLE_LABEL: Record<Participant["role"], string> = {
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
  external: "External",
};

const OVERSIGHT_ROLES: readonly (WorkspaceRole | undefined)[] = ["owner", "admin"];

/**
 * A group's participants. Mirrors backend groups/service/participants.py: a
 * manager removes anyone but themselves, except that one who is a workspace
 * Member cannot remove an Owner or Admin; anyone leaves but the last manager.
 */
export function Participants({ onChanged }: { onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  const manage = useCanManageGroup();
  const router = useRouter();
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  const query = readQuery ? `${readQuery}&limit=200` : "?limit=200";
  const { load, reload } = useLoad<Page<Participant>>(`${base}/participants${query}`);
  const directory = `/workspaces/${workspace.id}/directory`;
  const members = useLoad<Page<DirectoryEntry>>(manage ? `${directory}?limit=200` : null).load;
  const [error, setError] = useState<unknown>(null);

  async function run(call: () => Promise<unknown>) {
    setError(null);
    try {
      await call();
      reload();
      onChanged();
    } catch (caught) {
      setError(caught);
    }
  }

  const remove = (person: Participant) => {
    if (!window.confirm(`Remove ${person.display_name} from ${group.name}?`)) return;
    void run(() => api(`${base}/participants/${person.user_id}`, { method: "DELETE" }));
  };

  const leave = async () => {
    if (!window.confirm(`Leave ${group.name}?`)) return;
    setError(null);
    try {
      await api(`${base}/leave`, { method: "POST" });
    } catch (caught) {
      setError(caught);
      return;
    }
    router.replace(`/workspaces/${workspace.id}/groups`);
  };

  const active = load.state === "ready" ? load.data.items.filter((p) => p.status === "active") : [];
  const takesPart = active.some((p) => p.user_id === account.id);
  const managers = active.filter((p) => p.role === "manager");
  const lastManager = managers.length === 1 && managers[0].user_id === account.id;
  const workspaceRole = new Map(members.state === "ready" ? members.data.items.map((m) => [m.id, m.role]) : []);
  const removable = (person: Participant) =>
    manage &&
    person.user_id !== account.id &&
    (OVERSIGHT_ROLES.includes(workspace.role) ||
      (members.state === "ready" && !OVERSIGHT_ROLES.includes(workspaceRole.get(person.user_id))));

  return (
    <section className="stack">
      <h3>Participants</h3>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <ul className="list">
          {active.map((person) => (
            <li key={person.user_id} className="row">
              <span>
                {person.display_name}
                {person.user_id === account.id && <span className="muted"> (you)</span>}
                <span className="muted"> · {ROLE_LABEL[person.role]}</span>
              </span>
              {removable(person) && (
                <button type="button" className="secondary" onClick={() => remove(person)}>
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {load.state === "ready" && load.data.next_offset !== null && <p className="muted">Showing the first 200.</p>}
      {manage && load.state === "ready" && members.state === "ready" && (
        <AddParticipant
          directory={directory}
          everyone={members.data}
          inGroup={new Set(active.map((p) => p.user_id))}
          onAdd={(userId) =>
            run(() => api(`${base}/participants`, { method: "POST", body: { user_id: userId } }))
          }
        />
      )}
      {!oversight && takesPart && !lastManager && group.status === "active" && workspace.status === "active" && (
        <button type="button" className="secondary" onClick={leave}>
          Leave group
        </button>
      )}
    </section>
  );
}

/**
 * The people picker: active workspace members (GET {ws}/directory) who are not
 * in the group yet. Searching asks the API by name, so it also finds people
 * past the first 200.
 */
function AddParticipant({
  directory,
  everyone,
  inGroup,
  onAdd,
}: {
  directory: string;
  everyone: Page<DirectoryEntry>;
  inGroup: ReadonlySet<string>;
  onAdd: (userId: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const found = useLoad<Page<DirectoryEntry>>(
    query ? `${directory}?${new URLSearchParams({ limit: "200", q: query })}` : null,
  ).load;
  const people: Load<Page<DirectoryEntry>> = query ? found : { state: "ready", data: everyone };
  const candidates = people.state === "ready" ? people.data.items.filter((m) => !inGroup.has(m.id)) : [];

  if (!query && everyone.next_offset === null && candidates.length === 0) {
    return <p className="muted">Everyone in the workspace is already in this group.</p>;
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setQuery(String(new FormData(event.currentTarget).get("q") ?? "").trim());
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const userId = String(new FormData(event.currentTarget).get("user_id") ?? "");
    if (!userId) return;
    setBusy(true);
    await onAdd(userId);
    setBusy(false);
  }

  return (
    <div className="stack">
      <form onSubmit={search} className="row" role="search" aria-label="Find a member">
        <label>
          Find a member
          <input type="search" name="q" maxLength={80} placeholder="Part of a name" />
        </label>
        <button type="submit" className="secondary">
          Find
        </button>
      </form>
      {people.state === "loading" && <p className="muted">Loading…</p>}
      {people.state === "failed" && <ErrorText error={people.error} />}
      {people.state === "ready" &&
        (candidates.length === 0 ? (
          <p className="muted">No one else matches.</p>
        ) : (
          <form onSubmit={submit} className="row" aria-label="Add participant">
            <label>
              Add a workspace member
              <select name="user_id" defaultValue="" key={query}>
                <option value="" disabled>
                  Choose a member
                </option>
                {candidates.map((member) => (
                  <option key={member.id} value={member.id}>
                    {member.display_name}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" disabled={busy}>
              Add
            </button>
          </form>
        ))}
      {people.state === "ready" && people.data.next_offset !== null && (
        <p className="muted">Showing the first 200; search to narrow it down.</p>
      )}
    </div>
  );
}
