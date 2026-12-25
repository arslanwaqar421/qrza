"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Pager, usePageTrail } from "@/components/pager";
import { useAllPages } from "@/lib/client/all-pages";
import { actionLabel, actorName, AUDIT_ACTIONS, auditQuery, localDateTime, NO_FILTERS, type AuditFilters } from "@/lib/client/audit";
import { canReadAuditLog } from "@/lib/client/permissions";
import type { AuditEvent, CursorPage, Group, Member } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** The workspace's audit log, newest first, for its Owner and Admins. */
export default function AuditLogPage() {
  const { workspace } = useWorkspace();
  if (!canReadAuditLog(workspace)) {
    return <p className="muted">Only the workspace Owner and Admins can read the audit log.</p>;
  }
  return <AuditLog />;
}

function AuditLog() {
  const { workspace } = useWorkspace();
  const [filters, setFilters] = useState<AuditFilters>(NO_FILTERS);
  const trail = usePageTrail();
  const base = `/workspaces/${workspace.id}`;
  const { load } = useLoad<CursorPage<AuditEvent>>(`${base}/audit-events?${auditQuery(filters, trail.cursor)}`);
  const members = useAllPages<Member>(`${base}/members`).load;
  const groups = useAllPages<Group>(`${base}/groups`).load;
  const groupNames = new Map(groups.state === "ready" ? groups.data.map((g) => [g.id, g.name]) : []);

  function apply(next: AuditFilters) {
    setFilters(next);
    trail.reset();
  }

  return (
    <section className="stack">
      <p className="muted">
        Changes in this workspace and in the groups you take part in, newest first. Other groups&apos; events show in
        their Activity tab, read through oversight. Account numbers, tokens and email addresses are masked.
      </p>
      <FilterForm
        members={members.state === "ready" ? members.data : []}
        groups={groups.state === "ready" ? groups.data : []}
        onApply={apply}
      />
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.data.length === 0 ? (
          <p className="muted">{trail.cursor === null ? "No events match." : "No older events."}</p>
        ) : (
          <ol className="list" aria-label="Audit events">
            {load.data.data.map((event) => (
              <li key={event.id} className="stack">
                <span>{event.summary}</span>
                <span className="muted">
                  {actorName(event)} · <time dateTime={event.created_at}>{localDateTime(event.created_at)}</time> ·{" "}
                  <code>{event.action}</code>
                  {event.group_id !== null && ` · ${groupNames.get(event.group_id) ?? "a group"}`}
                </span>
                {(event.before !== null || event.after !== null) && <Change event={event} />}
              </li>
            ))}
          </ol>
        ))}
      <Pager trail={trail} next={load.state === "ready" ? load.data.next_cursor : null} />
    </section>
  );
}

/** What changed, as the API recorded it (already masked). React escapes it as text. */
function Change({ event }: { event: AuditEvent }) {
  return (
    <details>
      <summary>What changed</summary>
      <dl className="facts">
        {event.before !== null && (
          <>
            <dt>Before</dt>
            <dd>
              <pre>{JSON.stringify(event.before, null, 2)}</pre>
            </dd>
          </>
        )}
        {event.after !== null && (
          <>
            <dt>After</dt>
            <dd>
              <pre>{JSON.stringify(event.after, null, 2)}</pre>
            </dd>
          </>
        )}
      </dl>
    </details>
  );
}

function FilterForm({
  members,
  groups,
  onApply,
}: {
  members: Member[];
  groups: Group[];
  onApply: (filters: AuditFilters) => void;
}) {
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next: AuditFilters = {
      actor_id: String(form.get("actor_id") ?? ""),
      action: String(form.get("action") ?? ""),
      group_id: String(form.get("group_id") ?? ""),
      from: String(form.get("from") ?? ""),
      to: String(form.get("to") ?? ""),
    };
    if (next.from && next.to && next.from > next.to) {
      setError("The start date must be on or before the end date.");
      return;
    }
    setError(null);
    onApply(next);
  }

  function clear(event: FormEvent<HTMLFormElement>) {
    setError(null);
    onApply(NO_FILTERS);
    event.currentTarget.reset();
  }

  return (
    <form onSubmit={submit} onReset={clear} className="stack card" aria-label="Filter audit log">
      <div className="row">
        <label>
          Who
          <select name="actor_id" defaultValue="">
            <option value="">Anyone</option>
            {members.map((member) => (
              <option key={member.id} value={member.id}>
                {member.display_name}
              </option>
            ))}
          </select>
        </label>
        <label>
          What
          <select name="action" defaultValue="">
            <option value="">Any action</option>
            {AUDIT_ACTIONS.map((action) => (
              <option key={action} value={action}>
                {actionLabel(action)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Group
          <select name="group_id" defaultValue="">
            <option value="">Any</option>
            {groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input type="date" name="from" />
        </label>
        <label>
          To
          <input type="date" name="to" />
        </label>
      </div>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <div className="row">
        <button type="submit">Apply filters</button>
        <button type="reset" className="secondary">
          Clear
        </button>
      </div>
    </form>
  );
}
