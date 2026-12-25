"use client";

import Link from "next/link";

import { ErrorText } from "@/components/error-text";
import { actorName, localDateTime } from "@/lib/client/audit";
import { formatAmount } from "@/lib/client/money";
import { canCreateGroup, canManageInvitations } from "@/lib/client/permissions";
import type { Dashboard } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/**
 * The workspace's home: what the current user owes and is owed, payments
 * waiting on a confirmation, and recent activity in their own groups (never
 * through oversight).
 */
export default function WorkspaceHomePage() {
  const { workspace } = useWorkspace();
  const { load } = useLoad<Dashboard>(`/workspaces/${workspace.id}/dashboard`);

  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const { currency, outstanding, pending_to_confirm, pending_awaiting, recent_activity } = load.data;
  const text = (amount: string) => formatAmount(amount)?.text ?? "?";
  const net = formatAmount(outstanding.net);
  const groups = `/workspaces/${workspace.id}/groups`;
  return (
    <>
      <section className="stack" aria-label="Your totals">
        <dl className="facts">
          <dt>Owed to you</dt>
          <dd>
            {currency} {text(outstanding.owed_to_me)}
          </dd>
          <dt>You owe</dt>
          <dd>
            {currency} {text(outstanding.i_owe)}
          </dd>
          <dt>Net</dt>
          <dd className={net && net.sign < 0 ? "fail" : net && net.sign > 0 ? "ok" : undefined}>
            {net === null
              ? "Can't be shown"
              : net.sign === 0
                ? "All square"
                : `${net.sign > 0 ? "You're owed" : "You owe"} ${currency} ${net.text}`}
          </dd>
        </dl>
        {pending_to_confirm > 0 && (
          <p>
            {pending_to_confirm === 1 ? "1 payment waits" : `${pending_to_confirm} payments wait`} for you to confirm,
            under Payments in its group. <Link href={groups}>Your groups</Link>
          </p>
        )}
        {pending_awaiting > 0 && (
          <p className="muted">
            {pending_awaiting === 1 ? "1 of your payments waits" : `${pending_awaiting} of your payments wait`} for the
            recipient to confirm.
          </p>
        )}
      </section>
      <section className="stack" aria-label="Recent activity">
        <h2>Recent activity</h2>
        {recent_activity.length === 0 ? (
          <>
            <p className="muted">Nothing has happened in your groups yet.</p>
            <FirstSteps />
          </>
        ) : (
          <ol className="list">
            {recent_activity.map((item) => (
              <li key={item.id}>
                <span>{item.summary}</span>{" "}
                <span className="muted">
                  {actorName(item)} · <time dateTime={item.created_at}>{localDateTime(item.created_at)}</time>
                </span>
              </li>
            ))}
          </ol>
        )}
      </section>
    </>
  );
}

/** What to do first in a quiet workspace, for someone who may. */
function FirstSteps() {
  const { workspace } = useWorkspace();
  if (!canCreateGroup(workspace)) return null;
  const base = `/workspaces/${workspace.id}`;
  return (
    <div className="stack card" role="group" aria-label="First steps">
      <h3>First steps</h3>
      <ol className="bullets">
        {canManageInvitations(workspace) && (
          <li>
            <Link href={`${base}/invitations`}>Invite people</Link> to share expenses with.
          </li>
        )}
        <li>
          <Link href={`${base}/groups`}>Create a group</Link> and add them to it.
        </li>
        <li>Open the group and add an expense. QRZA works out who owes whom.</li>
      </ol>
    </div>
  );
}
