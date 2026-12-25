"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { PictureEditor } from "@/components/picture";
import { api } from "@/lib/client/api";
import { CURRENCIES } from "@/lib/client/currencies";
import { dialogs } from "@/lib/client/dialogs";
import { logoPath, setLogo } from "@/lib/client/files";
import {
  canArchiveWorkspace,
  canEditWorkspace,
  canOversee,
  canRestoreWorkspace,
  canSwitchOversight,
} from "@/lib/client/permissions";
import type { SettlementPolicy, Workspace } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

const POLICY_LABEL: Record<SettlementPolicy, string> = {
  automatic: "Settlements count as soon as they are recorded",
  recipient_confirmation: "The recipient confirms each settlement",
};

const LOCKED_NOTE = "The base currency is locked: the workspace already has an expense.";
const POLICY_NOTE =
  "A change applies to settlements recorded afterwards; pending ones keep the policy they were made with.";

export default function WorkspaceSettingsPage() {
  const { workspace, reload } = useWorkspace();
  const editable = canEditWorkspace(workspace);
  return (
    <section className="stack wide form">
      <h1>Settings</h1>
      {editable ? (
        <>
          <PictureEditor
            noun="logo"
            hint="Everyone in the workspace sees it. A square image works best; a wide one is shown whole."
            name={workspace.name}
            id={workspace.logo_id}
            kind="workspace"
            path={logoPath(workspace.id)}
            onSet={(file) => setLogo(workspace.id, file)}
            onChanged={reload}
          />
          <EditDetails workspace={workspace} onSaved={reload} />
          <EditSettings workspace={workspace} onSaved={reload} />
        </>
      ) : (
        <dl className="facts">
          <dt>Description</dt>
          <dd>{workspace.description ?? "None"}</dd>
          <dt>Base currency</dt>
          <dd>
            {workspace.base_currency}
            {workspace.currency_locked && <span className="muted"> (locked)</span>}
          </dd>
          <dt>Settlements</dt>
          <dd>{POLICY_LABEL[workspace.settlement_policy]}</dd>
        </dl>
      )}
      {canSwitchOversight(workspace) ? (
        <OversightSwitch workspace={workspace} onChanged={reload} />
      ) : (
        canOversee(workspace) &&
        workspace.type === "organization" && (
          <p className="muted">
            Oversight is {workspace.oversight_enabled ? "on" : "off"}.{" "}
            {workspace.oversight_enabled
              ? "Owners and Admins can read every group, read-only; each view is recorded in the audit log."
              : "Owners and Admins can open only the groups they take part in. Only the Owner can change this."}
          </p>
        )
      )}
      {canArchiveWorkspace(workspace) && <ArchiveWorkspace workspace={workspace} onArchived={reload} />}
      {canRestoreWorkspace(workspace) && <RestoreWorkspace workspace={workspace} onRestored={reload} />}
    </section>
  );
}

/** Send only what changed: the API refuses an empty edit. */
function changed(workspace: Workspace, next: Partial<Workspace>): Partial<Workspace> {
  return Object.fromEntries(
    Object.entries(next).filter(([key, value]) => workspace[key as keyof Workspace] !== value),
  );
}

/** A form that PATCHes ``path`` with the fields that changed, then reloads the workspace. */
function useSave(path: string, onSaved: () => void) {
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  async function save(changes: Partial<Workspace>) {
    if (Object.keys(changes).length === 0) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api<Workspace>(path, { method: "PATCH", body: changes });
      setSaved(true);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return { error, saved, busy, save };
}

function SaveFooter({ label, error, saved, busy }: { label: string; error: unknown; saved: boolean; busy: boolean }) {
  return (
    <>
      {error !== null && <ErrorText error={error} />}
      {saved && <p className="ok">Saved.</p>}
      <button type="submit" disabled={busy}>
        {busy ? "Saving…" : label}
      </button>
    </>
  );
}

/** Name and description: PATCH {ws}. */
function EditDetails({ workspace, onSaved }: { workspace: Workspace; onSaved: () => void }) {
  const { save, ...state } = useSave(`/workspaces/${workspace.id}`, onSaved);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void save(
      changed(workspace, {
        name: String(form.get("name") ?? ""),
        description: String(form.get("description") ?? "") || null,
      }),
    );
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Workspace details">
      <label>
        Name
        <input name="name" required maxLength={80} defaultValue={workspace.name} />
      </label>
      <label>
        Description
        <input name="description" maxLength={500} defaultValue={workspace.description ?? ""} />
      </label>
      <SaveFooter label="Save details" {...state} />
    </form>
  );
}

/** Base currency (until the first expense locks it) and settlement policy: PATCH {ws}/settings. */
function EditSettings({ workspace, onSaved }: { workspace: Workspace; onSaved: () => void }) {
  const { save, ...state } = useSave(`/workspaces/${workspace.id}/settings`, onSaved);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void save(
      changed(workspace, {
        // A disabled (locked) select is left out of the form data.
        base_currency: String(form.get("base_currency") ?? workspace.base_currency),
        settlement_policy: String(form.get("settlement_policy")) as SettlementPolicy,
      }),
    );
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Workspace settings">
      <label>
        Base currency
        <select
          name="base_currency"
          defaultValue={workspace.base_currency}
          disabled={workspace.currency_locked}
          aria-describedby={workspace.currency_locked ? "currency-locked" : undefined}
        >
          {CURRENCIES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
      {workspace.currency_locked && (
        <p id="currency-locked" className="muted">
          {LOCKED_NOTE}
        </p>
      )}
      <label>
        Settlements
        <select name="settlement_policy" defaultValue={workspace.settlement_policy}>
          {(Object.keys(POLICY_LABEL) as SettlementPolicy[]).map((policy) => (
            <option key={policy} value={policy}>
              {POLICY_LABEL[policy]}
            </option>
          ))}
        </select>
      </label>
      <p className="muted">{POLICY_NOTE}</p>
      <SaveFooter label="Save settings" {...state} />
    </form>
  );
}

/**
 * The Owner's oversight switch (off by default). While it is on, Owners and
 * Admins may read every group, read-only, and every such read is audited.
 */
function OversightSwitch({ workspace, onChanged }: { workspace: Workspace; onChanged: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const on = workspace.oversight_enabled;

  async function toggle() {
    const sure =
      on ||
      (await dialogs.confirm({
        title: "Turn oversight on?",
        text: "Owners and Admins will be able to read every group in this workspace.",
        action: "Turn on",
      }));
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>(`/workspaces/${workspace.id}/settings`, {
        method: "PATCH",
        body: { oversight_enabled: !on },
      });
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack card" aria-label="Oversight">
      <h2>Oversight is {on ? "on" : "off"}</h2>
      <p>
        Oversight lets you and the workspace&apos;s Admins open every group here, including groups you don&apos;t
        take part in, to read its expenses, balances, debts and payments. Nothing can be changed through oversight.
      </p>
      <p className="muted">
        It is off by default. Every group or item read through oversight is recorded in the audit log, with who read
        it and when, and shows in that group&apos;s activity.
      </p>
      {error !== null && <ErrorText error={error} />}
      <button type="button" className={on ? "secondary" : undefined} onClick={toggle} disabled={busy}>
        {busy ? "Saving…" : on ? "Turn oversight off" : "Turn oversight on"}
      </button>
    </section>
  );
}

function RestoreWorkspace({ workspace, onRestored }: { workspace: Workspace; onRestored: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function restore() {
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>(`/workspaces/${workspace.id}/restore`, { method: "POST" });
      onRestored();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack card">
      <h2>Restore this workspace</h2>
      <p className="muted">Members can make changes again once it is restored.</p>
      {error !== null && <ErrorText error={error} />}
      {confirming ? (
        <div className="row">
          <button type="button" onClick={restore} disabled={busy}>
            {busy ? "Restoring…" : `Restore ${workspace.name}`}
          </button>
          <button type="button" onClick={() => setConfirming(false)} className="secondary" disabled={busy}>
            Cancel
          </button>
        </div>
      ) : (
        <button type="button" onClick={() => setConfirming(true)} className="secondary">
          Restore workspace…
        </button>
      )}
    </div>
  );
}

function ArchiveWorkspace({ workspace, onArchived }: { workspace: Workspace; onArchived: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function archive() {
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>(`/workspaces/${workspace.id}/archive`, { method: "POST" });
      onArchived();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="stack card">
      <h2>Archive this workspace</h2>
      <p className="muted">An archived workspace becomes read-only for everyone.</p>
      {error !== null && <ErrorText error={error} />}
      {confirming ? (
        <div className="row">
          <button type="button" onClick={archive} disabled={busy} className="danger">
            {busy ? "Archiving…" : `Archive ${workspace.name}`}
          </button>
          <button type="button" onClick={() => setConfirming(false)} className="secondary">
            Cancel
          </button>
        </div>
      ) : (
        <button type="button" onClick={() => setConfirming(true)} className="secondary">
          Archive workspace…
        </button>
      )}
    </div>
  );
}
