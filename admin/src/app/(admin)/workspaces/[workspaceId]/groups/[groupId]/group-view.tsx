"use client";

import Link from "next/link";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import { type FormEvent, type ReactNode, useLayoutEffect, useRef, useState } from "react";

import { ErrorText } from "@/components/error-text";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { PageLoading } from "@/components/loading";
import { BackLink } from "@/components/page-head";
import { Picture, PictureEditor } from "@/components/picture";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { groupImagePath, setGroupImage } from "@/lib/client/files";
import { canManageGroup, GroupContext, useCanManageGroup, useCanRestoreGroup, useGroup } from "@/lib/client/group";
import { isUuid } from "@/lib/client/ids";
import { canOversee, isGuest } from "@/lib/client/permissions";
import { showCurrent } from "@/lib/client/show-current";
import type { Group, Workspace } from "@/lib/client/types";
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
  const pathname = usePathname();
  const { groupId } = useParams<{ groupId: string }>();
  const oversight = useSearchParams().get("view") === "oversight" && canOversee(workspace);
  const readQuery = oversight ? "?oversight=true" : "";
  const valid = isUuid(groupId);
  const { load, reload } = useLoad<Group>(
    valid ? `/workspaces/${workspace.id}/groups/${groupId}${readQuery}` : null,
  );

  if (!valid) return <p className="fail">That group doesn&apos;t exist.</p>;
  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") {
    return isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />;
  }

  const group = load.data;
  const tabs = groupTabs(workspace, group, oversight);
  const at = tabs.find((tab) => tab.path === pathname);
  return (
    <GroupContext.Provider value={{ group, oversight, readQuery, reload }}>
      {/* A page deeper in, such as one expense, has its own heading and way back. */}
      {at && <GroupHead tabs={tabs} current={at.path} />}
      {oversight && (
        <p className="muted">
          You&apos;re viewing this group through oversight. It is read-only here, and each view is recorded in the audit
          log.
        </p>
      )}
      {children}
    </GroupContext.Provider>
  );
}

interface GroupTab {
  path: string;
  label: string;
}

/**
 * The group's pages for this person. Recurring expenses have no oversight read, so
 * that tab is left out there; a guest of the group has neither its report nor its
 * recurring expenses. Settings are for the people who can change them.
 */
function groupTabs(workspace: Workspace, group: Group, oversight: boolean): GroupTab[] {
  const base = `/workspaces/${workspace.id}/groups/${group.id}`;
  const guest = isGuest(workspace);
  return [
    { path: base, label: "Expenses" },
    { path: `${base}/payments`, label: "Payments" },
    { path: `${base}/people`, label: "People" },
    { path: `${base}/activity`, label: "Activity" },
    ...(guest ? [] : [{ path: `${base}/report`, label: "Report" }]),
    ...(oversight || guest ? [] : [{ path: `${base}/recurring`, label: "Recurring" }]),
    ...(canManageGroup(workspace, group, oversight) ? [{ path: `${base}/settings`, label: "Settings" }] : []),
  ];
}

/** The group's name and its tabs, which keep an oversight view on each. */
function GroupHead({ tabs, current }: { tabs: GroupTab[]; current: string }) {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const view = oversight ? "?view=oversight" : "";
  const nav = useRef<HTMLElement>(null);
  useLayoutEffect(() => showCurrent(nav.current), [current]);
  const sub = [group.status === "archived" && "Archived", group.is_manager && !oversight && "You manage it"]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="stack">
      {isGuest(workspace) ? (
        <BackLink href="/">Home</BackLink>
      ) : (
        <BackLink href={`/workspaces/${workspace.id}/groups`}>All groups</BackLink>
      )}
      <header className="head">
        <Picture name={group.name} id={group.image_id} kind="group" size={3} />
        <div className="grow">
          <h1>{group.name}</h1>
          {sub && <p className="sub">{sub}</p>}
        </div>
      </header>
      <nav ref={nav} className="tabs" aria-label="Group">
        {tabs.map((tab) => (
          <Link
            key={tab.path}
            href={`${tab.path}${view}`}
            scroll={false}
            aria-current={current === tab.path ? "page" : undefined}
          >
            {tab.label}
          </Link>
        ))}
      </nav>
    </div>
  );
}

/** The group's first page: what was spent, and where that leaves everyone. */
export function GroupView() {
  const [round, setRound] = useState(0);
  return (
    <>
      <GroupIntro />
      <div className="cols">
        <Expenses onAdded={() => setRound((r) => r + 1)} />
        <Balances round={round} />
      </div>
    </>
  );
}

/** Payments people recorded, and what the current user still owes or is owed here. */
export function GroupPayments() {
  const [round, setRound] = useState(0);
  return (
    <>
      <Settlements onChanged={() => setRound((r) => r + 1)} />
      <GroupDebts round={round} />
    </>
  );
}

/** Who is in the group, and who from outside was invited. */
export function GroupPeople() {
  return (
    <>
      <Participants />
      <GroupInvitations />
    </>
  );
}

/** The current user's own debts in this group; oversight shows only others' debts, so none. */
function GroupDebts({ round }: { round: number }) {
  const { group, oversight } = useGroup();
  if (oversight) return null;
  return <DebtList groupId={group.id} round={round} />;
}

/** Runs one change to the group, then reads it again. */
function useGroupChange() {
  const { reload } = useGroup();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function run(call: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    try {
      await call();
      reload();
      dialogs.toast(done);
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
    await run(() => api<Group>(`/workspaces/${workspace.id}/groups/${group.id}/restore`, { method: "POST" }), "Group restored");
  }

  return (
    <>
      {group.description && <p>{group.description}</p>}
      {restorable && (
        <div className="stack card">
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
export function GroupSettings() {
  const { workspace } = useWorkspace();
  const { group, reload } = useGroup();
  const manage = useCanManageGroup();
  const { run, busy, error } = useGroupChange();
  const url = `/workspaces/${workspace.id}/groups/${group.id}`;

  if (!manage) return <p className="muted">Only people who manage an active group can change its settings.</p>;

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
    await run(() => api<Group>(url, { method: "PATCH", body: changes }), "Changes saved");
  }

  async function archive() {
    const sure = await dialogs.confirm({
      title: `Archive ${group.name}?`,
      text: "It becomes read-only for everyone. You can restore it later.",
      action: "Archive group",
      stop: true,
    });
    if (!sure) return;
    await run(() => api<Group>(`${url}/archive`, { method: "POST" }), "Group archived");
  }

  return (
    <form onSubmit={save} className="stack form" aria-label="Group details">
      <h2>Group settings</h2>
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
