"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { useCanManageGroup, useGroup } from "@/lib/client/group";
import { useAccount } from "@/lib/client/session";
import type { Member, Page, Participant } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const ROLE_LABEL: Record<Participant["role"], string> = {
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
  external: "External",
};

export function Participants({ onChanged }: { onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const account = useAccount();
  const manage = useCanManageGroup();
  const router = useRouter();
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  const query = readQuery ? `${readQuery}&limit=200` : "?limit=200";
  const { load, reload } = useLoad<Page<Participant>>(`${base}/participants${query}`);
  const [error, setError] = useState<unknown>(null);

  async function run(call: () => Promise<unknown>, after: () => void = () => {}) {
    setError(null);
    try {
      await call();
      reload();
      onChanged();
      after();
    } catch (caught) {
      setError(caught);
    }
  }

  const remove = (person: Participant) => {
    if (!window.confirm(`Remove ${person.display_name} from ${group.name}?`)) return;
    void run(() => api(`${base}/participants/${person.user_id}`, { method: "DELETE" }));
  };

  const leave = () => {
    if (!window.confirm(`Leave ${group.name}?`)) return;
    void run(
      () => api(`${base}/leave`, { method: "POST" }),
      () => router.replace(`/workspaces/${workspace.id}/groups`),
    );
  };

  const active = load.state === "ready" ? load.data.items.filter((p) => p.status === "active") : [];
  const takesPart = active.some((p) => p.user_id === account.id);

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
              {manage && person.user_id !== account.id && (
                <button type="button" className="secondary" onClick={() => remove(person)}>
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {manage && load.state === "ready" && (
        <AddParticipant
          present={new Set(active.map((p) => p.user_id))}
          onAdd={(userId) =>
            run(() => api(`${base}/participants`, { method: "POST", body: { user_id: userId } }))
          }
        />
      )}
      {!oversight && takesPart && group.status === "active" && workspace.status === "active" && (
        <button type="button" className="secondary" onClick={leave}>
          Leave group
        </button>
      )}
    </section>
  );
}

function AddParticipant({ present, onAdd }: { present: Set<string>; onAdd: (userId: string) => Promise<void> }) {
  const { workspace } = useWorkspace();
  const { load } = useLoad<Page<Member>>(`/workspaces/${workspace.id}/members?limit=200`);
  const [busy, setBusy] = useState(false);

  if (load.state !== "ready") return null;
  const candidates = load.data.items.filter((m) => m.status === "active" && !present.has(m.id));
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
