"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Picture } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { useAllPages } from "@/lib/client/all-pages";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { useCanManageGroup, useGroup } from "@/lib/client/group";
import { isGuest } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { DirectoryEntry, Participant, WorkspaceAccess } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { type Load } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const ROLE_LABEL: Record<Participant["role"], string> = {
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
  external: "Guest",
};

const OVERSIGHT_ROLES: readonly (WorkspaceAccess | undefined)[] = ["owner", "admin"];

/**
 * A group's participants. Mirrors backend groups/service/participants.py: a
 * manager removes anyone but themselves, except that one who is a workspace
 * Member cannot remove an Owner or Admin; anyone leaves but the last manager.
 */
export function Participants() {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  const manage = useCanManageGroup();
  const router = useRouter();
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  const query = readQuery ? `${readQuery}&limit=100` : "?limit=100";
  const list = useCursorList<Participant>(`${base}/participants${query}`);
  const { load, reload, items } = list;
  const directory = `/workspaces/${workspace.id}/directory`;
  const members = useAllPages<DirectoryEntry>(manage ? directory : null).load;
  const [error, setError] = useState<unknown>(null);

  async function run(call: () => Promise<unknown>) {
    setError(null);
    try {
      await call();
      reload();
    } catch (caught) {
      setError(caught);
    }
  }

  const remove = async (person: Participant) => {
    const sure = await dialogs.confirm({
      title: `Remove ${person.display_name}?`,
      text: `They will lose access to ${group.name}. Past expenses stay as they are.`,
      action: "Remove",
      stop: true,
    });
    if (!sure) return;
    void run(() => api(`${base}/participants/${person.user_id}`, { method: "DELETE" }));
  };

  const leave = async () => {
    const sure = await dialogs.confirm({
      title: `Leave ${group.name}?`,
      text: "Someone who manages it can add you again.",
      action: "Leave group",
      stop: true,
    });
    if (!sure) return;
    setError(null);
    try {
      await api(`${base}/leave`, { method: "POST" });
    } catch (caught) {
      setError(caught);
      return;
    }
    // A guest who leaves has nothing left to see in this workspace.
    router.replace(isGuest(workspace) ? "/" : `/workspaces/${workspace.id}/groups`);
  };

  const active = items.filter((p) => p.status === "active");
  const takesPart = active.some((p) => p.user_id === account.id);
  const managers = active.filter((p) => p.role === "manager");
  const lastManager = managers.length === 1 && managers[0].user_id === account.id;
  const workspaceRole = new Map(members.state === "ready" ? members.data.map((m) => [m.id, m.role]) : []);
  const removable = (person: Participant) =>
    manage &&
    person.user_id !== account.id &&
    (OVERSIGHT_ROLES.includes(workspace.role) ||
      (members.state === "ready" && !OVERSIGHT_ROLES.includes(workspaceRole.get(person.user_id))));

  return (
    <section className="stack">
      <h2>People</h2>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <ul className="list">
          {active.map((person) => (
            <li key={person.user_id} className="line">
              <Picture name={person.display_name} id={person.avatar_id} kind="person" size={2.4} />
              <span className="grow">
                <span className="title">
                  {person.display_name}
                  {person.user_id === account.id && <span className="muted"> (you)</span>}
                </span>
                <span className="sub">{ROLE_LABEL[person.role]}</span>
              </span>
              {removable(person) && (
                <button
                  type="button"
                  className="link"
                  aria-label={`Remove ${person.display_name}`}
                  onClick={() => remove(person)}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <ShowMore list={list} />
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
 * in the group yet, every page of them. Searching asks the API by name.
 */
function AddParticipant({
  directory,
  everyone,
  inGroup,
  onAdd,
}: {
  directory: string;
  everyone: DirectoryEntry[];
  inGroup: ReadonlySet<string>;
  onAdd: (userId: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const found = useAllPages<DirectoryEntry>(query ? `${directory}?${new URLSearchParams({ q: query })}` : null).load;
  const people: Load<DirectoryEntry[]> = query ? found : { state: "ready", data: everyone };
  const candidates = people.state === "ready" ? people.data.filter((m) => !inGroup.has(m.id)) : [];

  if (!query && candidates.length === 0) {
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
      {people.state === "loading" && <Loading />}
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
    </div>
  );
}
