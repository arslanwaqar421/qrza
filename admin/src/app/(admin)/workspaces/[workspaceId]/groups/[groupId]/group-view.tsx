"use client";

import Link from "next/link";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

import { ErrorText } from "@/components/error-text";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { Named, PictureEditor } from "@/components/picture";
import { api } from "@/lib/client/api";
import { groupImagePath, setGroupImage } from "@/lib/client/files";
import { GroupContext, useCanManageGroup, useCanRestoreGroup, useGroup } from "@/lib/client/group";
import { isUuid } from "@/lib/client/ids";
import { canOversee, isGuest } from "@/lib/client/permissions";
import type { Group } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { DebtList } from "../../debts/debt-list";
import { Balances } from "./balances";
import { Expenses } from "./expenses";
import { GroupInvitations } from "./invitations";
import { Participants } from "./participants";
import { Settlements } from "./settlements";

/**
 * Loads the group for every page under it and provides it as GroupContext.
 * ``?view=oversight`` reads it as a workspace Owner or Admin (read-only).
 */
export function GroupShell({ children }: { children: ReactNode }) {
  const { workspace } = useWorkspace();
  const { groupId } = useParams<{ groupId: string }>();
  const oversight = useSearchParams().get("view") === "oversight" && canOversee(workspace);
  const readQuery = oversight ? "?oversight=true" : "";
  const valid = isUuid(groupId);
  const { load, reload } = useLoad<Group>(
    valid ? `/workspaces/${workspace.id}/groups/${groupId}${readQuery}` : null,
  );

  if (!valid) return <p className="fail">That group doesn&apos;t exist.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") {
    return isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />;
  }

  const group = load.data;
  const guest = isGuest(workspace);
  return (
    <GroupContext.Provider value={{ group, oversight, readQuery, reload }}>
      <section className="stack">
        {!guest && (
          <p>
            <Link href={`/workspaces/${workspace.id}/groups`}>All groups</Link>
          </p>
        )}
        <h2>
          <Named name={group.name} id={group.image_id} kind="group" size={2.25}>
            {group.name}
            {group.status === "archived" && <span className="muted"> (archived)</span>}
          </Named>
        </h2>
        {oversight && (
          <p className="muted">
            You&apos;re viewing this group through oversight. It is read-only here, and each view is recorded in the
            audit log.
          </p>
        )}
        <GroupTabs workspaceId={workspace.id} groupId={group.id} oversight={oversight} guest={guest} />
        {children}
      </section>
    </GroupContext.Provider>
  );
}

/**
 * Overview, Activity, Report and Recurring of the group, keeping an oversight view
 * on each. Recurring expenses have no oversight read, so that tab is left out there;
 * a guest of the group has neither its report nor its recurring expenses.
 */
function GroupTabs({
  workspaceId,
  groupId,
  oversight,
  guest,
}: {
  workspaceId: string;
  groupId: string;
  oversight: boolean;
  guest: boolean;
}) {
  const pathname = usePathname();
  const base = `/workspaces/${workspaceId}/groups/${groupId}`;
  const view = oversight ? "?view=oversight" : "";
  const tabs = [
    { path: base, label: "Overview" },
    { path: `${base}/activity`, label: "Activity" },
    ...(guest ? [] : [{ path: `${base}/report`, label: "Report" }]),
    ...(oversight || guest ? [] : [{ path: `${base}/recurring`, label: "Recurring" }]),
  ];
  return (
    <nav className="tabs" aria-label="Group">
      {tabs.map((tab) => (
        <Link key={tab.path} href={`${tab.path}${view}`} aria-current={pathname === tab.path ? "page" : undefined}>
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}

/**
 * The group's own page: the money first (balances, expenses, payments, debts), then
 * the people, and last the settings, which are rarely needed.
 */
export function GroupView() {
  const [round, setRound] = useState(0);
  return (
    <>
      <GroupIntro />
      <Balances round={round} />
      <Expenses />
      <Settlements onChanged={() => setRound((r) => r + 1)} />
      <GroupDebts round={round} />
      <Participants onChanged={() => setRound((r) => r + 1)} />
      <GroupInvitations />
      <GroupSettings />
    </>
  );
}

/** The current user's own debts in this group; oversight shows only others' debts, so none. */
function GroupDebts({ round }: { round: number }) {
  const { group, oversight } = useGroup();
  if (oversight) return null;
  return (
    <section className="stack">
      <h3>Your debts in this group</h3>
      <DebtList groupId={group.id} round={round} />
    </section>
  );
}

/** Runs one change to the group, then reads it again. */
function useGroupChange() {
  const { reload } = useGroup();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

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

  return { run, busy, error };
}

/** What the group is for and, once archived, how to bring it back. */
function GroupIntro() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const restorable = useCanRestoreGroup();
  const { run, busy, error } = useGroupChange();

  async function restore() {
    await run(() => api<Group>(`/workspaces/${workspace.id}/groups/${group.id}/restore`, { method: "POST" }));
  }

  return (
    <>
      {group.description && <p>{group.description}</p>}
      {restorable && (
        <div className="stack">
          <p className="muted">This group is archived and read-only. Restore it to make changes again.</p>
          {error !== null && <ErrorText error={error} />}
          <div className="row">
            <button type="button" disabled={busy} onClick={restore}>
              Restore group
            </button>
          </div>
        </div>
      )}
    </>
  );
}

/** Renaming and archiving, for the people who manage the group. */
function GroupSettings() {
  const { workspace } = useWorkspace();
  const { group, reload } = useGroup();
  const manage = useCanManageGroup();
  const restorable = useCanRestoreGroup();
  const { run, busy, error } = useGroupChange();
  const url = `/workspaces/${workspace.id}/groups/${group.id}`;

  if (!manage || restorable) return null;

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

  return (
    <form onSubmit={save} className="stack" aria-label="Group details">
      <h3>Group settings</h3>
      <PictureEditor
        noun="picture"
        name={group.name}
        id={group.image_id}
        kind="group"
        path={groupImagePath(workspace.id, group.id)}
        onSet={(file) => setGroupImage(workspace.id, group.id, file)}
        onChanged={reload}
      />
      <label>
        Name
        <input name="name" required maxLength={80} defaultValue={group.name} />
      </label>
      <label>
        Description
        <input name="description" maxLength={500} defaultValue={group.description ?? ""} />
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
