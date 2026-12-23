"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { useCanManageGroup, useGroup } from "@/lib/client/group";
import { useAccount } from "@/lib/client/session";
import type { CursorPage, Member, Participant, WorkspaceRole } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useLoad } from "@/lib/client/use-load";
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
  const query = readQuery ? `${readQuery}&limit=100` : "?limit=100";
  const list = useCursorList<Participant>(`${base}/participants${query}`);
  const { load, reload, items } = list;
  const members = useLoad<CursorPage<Member>>(manage ? `/workspaces/${workspace.id}/members?limit=100` : null).load;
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

  const active = items.filter((p) => p.status === "active");
  const takesPart = active.some((p) => p.user_id === account.id);
  const managers = active.filter((p) => p.role === "manager");
  const lastManager = managers.length === 1 && managers[0].user_id === account.id;
  const activeMembers = members.state === "ready" ? members.data.data.filter((m) => m.status === "active") : [];
  const workspaceRole = new Map(activeMembers.map((m) => [m.id, m.role]));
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
      <ShowMore list={list} />
      {manage && load.state === "ready" && members.state === "ready" && (
        <AddParticipant
          candidates={activeMembers.filter((m) => !active.some((p) => p.user_id === m.id))}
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

function AddParticipant({ candidates, onAdd }: { candidates: Member[]; onAdd: (userId: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);

  if (candidates.length === 0) return <p className="muted">Everyone in the workspace is already in this group.</p>;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const userId = String(new FormData(event.currentTarget).get("user_id") ?? "");
    if (!userId) return;
    setBusy(true);
    await onAdd(userId);
    setBusy(false);
  }

  return (
    <form onSubmit={submit} className="row" aria-label="Add participant">
      <label>
        Add a workspace member
        <select name="user_id" defaultValue="">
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
  );
}
