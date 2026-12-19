"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { CURRENCIES } from "@/lib/client/currencies";
import { canArchiveWorkspace, canEditWorkspace, canOversee, canSwitchOversight } from "@/lib/client/permissions";
import type { SettlementPolicy, Workspace } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

const POLICY_LABEL: Record<SettlementPolicy, string> = {
  automatic: "Settlements count as soon as they are recorded",
  recipient_confirmation: "The recipient confirms each settlement",
};

export default function WorkspaceSettingsPage() {
  const { workspace, reload } = useWorkspace();
  const editable = canEditWorkspace(workspace);
  return (
    <section className="stack">
      {editable ? (
        <EditWorkspace workspace={workspace} onSaved={reload} />
      ) : (
        <dl className="facts">
          <dt>Description</dt>
          <dd>{workspace.description ?? "None"}</dd>
          <dt>Base currency</dt>
          <dd>{workspace.base_currency}</dd>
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
    </section>
  );
}

function EditWorkspace({ workspace, onSaved }: { workspace: Workspace; onSaved: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next = {
      name: String(form.get("name") ?? ""),
      description: String(form.get("description") ?? "") || null,
      base_currency: String(form.get("base_currency") ?? workspace.base_currency),
      settlement_policy: String(form.get("settlement_policy")) as SettlementPolicy,
    };
    // Send only what changed: the API refuses an empty edit.
    const changes = Object.fromEntries(
      Object.entries(next).filter(([key, value]) => workspace[key as keyof typeof next] !== value),
    );
    if (Object.keys(changes).length === 0) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api<Workspace>(`/workspaces/${workspace.id}`, { method: "PATCH", body: changes });
      setSaved(true);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Workspace settings">
      <label>
        Name
        <input name="name" required maxLength={80} defaultValue={workspace.name} />
      </label>
      <label>
        Description
        <input name="description" maxLength={500} defaultValue={workspace.description ?? ""} />
      </label>
      <label>
        Base currency
        <select name="base_currency" defaultValue={workspace.base_currency}>
          {CURRENCIES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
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
      {error !== null && <ErrorText error={error} />}
      {saved && <p className="ok">Saved.</p>}
      <button type="submit" disabled={busy}>
        {busy ? "Saving…" : "Save changes"}
      </button>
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
    if (!on && !window.confirm("Turn oversight on? Owners and Admins will be able to read every group in this workspace.")) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>(`/workspaces/${workspace.id}`, { method: "PATCH", body: { oversight_enabled: !on } });
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack card" aria-label="Oversight">
      <h3>Oversight is {on ? "on" : "off"}</h3>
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
    <div className="stack card danger-zone">
      <h3>Archive this workspace</h3>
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
