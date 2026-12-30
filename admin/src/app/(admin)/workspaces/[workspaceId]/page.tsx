"use client";

import Link from "next/link";
import { useState } from "react";

import { MonthBars } from "@/components/charts";
import { ErrorText } from "@/components/error-text";
import { Icon, type IconName } from "@/components/icon";
import { Loading, PageLoading } from "@/components/loading";
import { ShowMore } from "@/components/show-more";
import { Totals } from "@/components/totals";
import { When } from "@/components/when";
import { useAllPages } from "@/lib/client/all-pages";
import { actorName } from "@/lib/client/audit";
import { localDate } from "@/lib/client/dates";
import { dialogs } from "@/lib/client/dialogs";
import { SETTLEMENT_METHOD_LABEL } from "@/lib/client/labels";
import { canCreateGroup, canManageInvitations, canReadWorkspaceReport } from "@/lib/client/permissions";
import { chartMonths, monthsBefore } from "@/lib/client/reports";
import { useAccount } from "@/lib/client/session";
import { type Together, together } from "@/lib/client/together";
import type { Dashboard, Group, WorkspaceReport } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { answerTogether, askWhyRejected, settlementText, useWaiting } from "@/lib/client/waiting";
import { useWorkspace } from "@/lib/client/workspace";

/** How many months of spending the home page shows. */
const MONTHS = 6;
/** How long an answered payment takes to fold away (globals.css, .fold). */
const FOLD_MS = 280;

/**
 * The workspace's home: what the current user owes and is owed, payments
 * waiting on their confirmation, the workspace's spending for those who may
 * read it, and recent activity in their own groups (never through oversight).
 */
export default function WorkspaceHomePage() {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const { load, reload } = useLoad<Dashboard>(`/workspaces/${workspace.id}/dashboard`);

  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const { currency, outstanding, pending_awaiting, recent_activity } = load.data;
  return (
    <>
      <h1>Salaam, {account.display_name}</h1>
      <Totals
        label="Your totals"
        currency={currency}
        owedToMe={outstanding.owed_to_me}
        iOwe={outstanding.i_owe}
        net={outstanding.net}
      />
      <WaitingForYou awaiting={pending_awaiting} onAnswered={reload} />
      <div className={canReadWorkspaceReport(workspace) ? "cols" : undefined}>
        {canReadWorkspaceReport(workspace) && <SpendingByMonth />}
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
                <li key={item.id} className="line">
                  <span className="tile-icon">
                    <Icon name={ENTITY_ICON[item.entity_type] ?? "clock"} />
                  </span>
                  <span className="grow">
                    <span>{item.summary}</span>
                    <span className="sub">
                      {actorName(item)}, <When at={item.created_at} />
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </>
  );
}

const ENTITY_ICON: Record<string, IconName> = {
  expense: "receipt",
  settlement: "debts",
  debt: "debts",
  group: "groups",
  participant: "person",
  member: "person",
};

/** Payments to the current user that count only once they say the money came. */
function WaitingForYou({ awaiting, onAnswered }: { awaiting: number; onAnswered: () => void }) {
  const { workspace } = useWorkspace();
  const list = useWaiting();
  const some = list !== null && list.items.length > 0;
  const groups = useAllPages<Group>(some ? `/workspaces/${workspace.id}/groups` : null).load;
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Answered here, and folding away until the list is read again.
  const [answered, setAnswered] = useState<ReadonlySet<string>>(new Set());
  if (list === null) return null;

  async function answer(payment: Together, action: "confirm" | "reject") {
    const note = action === "reject" ? await askWhyRejected(payment) : "";
    if (note === null) return;
    const [{ id }] = payment.items;
    setBusy(id);
    setError(null);
    try {
      await answerTogether(workspace.id, payment, action, note);
      setAnswered((ids) => new Set(ids).add(id));
      dialogs.toast(action === "confirm" ? "Payment confirmed" : "They will be told");
      onAnswered();
      setTimeout(() => list?.reload(), FOLD_MS);
    } catch (caught) {
      setError(caught);
      // It may have been cancelled meanwhile: show what waits now.
      list?.reload();
    } finally {
      setBusy(null);
    }
  }

  const groupName = (id: string) =>
    groups.state === "ready" ? groups.data.find((group) => group.id === id)?.name : undefined;

  return (
    <section className="stack" aria-label="Waiting for you">
      <h2>Waiting for you</h2>
      {error !== null && <ErrorText error={error} />}
      {list.load.state === "loading" && <Loading lines={2} />}
      {list.load.state === "failed" && <ErrorText error={list.load.error} />}
      {list.load.state === "ready" && !some && (
        <p className="muted">All done. New payments to confirm will show up here.</p>
      )}
      {some && (
        <div>
          {together(list.items).map((payment) => {
            const [settlement] = payment.items;
            const several = payment.items.length > 1;
            const oneGroup = payment.items.every((item) => item.group_id === settlement.group_id);
            const group = oneGroup ? groupName(settlement.group_id) : undefined;
            const gone = answered.has(settlement.id);
            const base = `/workspaces/${workspace.id}/groups/${settlement.group_id}`;
            return (
              <div key={settlement.id} className={gone ? "fold shut" : "fold"}>
                <div>
                  <div className="ask" role="group" aria-label={`Payment from ${payerName(payment)}`}>
                    <p>
                      <strong>
                        {payerName(payment)} paid you {settlementText(payment)}
                      </strong>
                      <br />
                      <span className="sub">
                        {SETTLEMENT_METHOD_LABEL[settlement.method] ?? "Another way"}, for{" "}
                        {several ? (
                          `${payment.items.length} bills`
                        ) : (
                          <Link href={`${base}/expenses/${settlement.expense_id}`}>an expense</Link>
                        )}
                        {group && ` in ${group}`}
                        {settlement.note && ` (${settlement.note})`}
                      </span>
                    </p>
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy !== null || gone}
                      onClick={() => answer(payment, "reject")}
                    >
                      Not received
                    </button>
                    <button type="button" disabled={busy !== null || gone} onClick={() => answer(payment, "confirm")}>
                      Confirm
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      <ShowMore list={list} />
      {awaiting > 0 && (
        <p className="muted">
          {awaiting === 1 ? "1 of your payments waits" : `${awaiting} of your payments wait`} for the recipient to
          confirm.
        </p>
      )}
    </section>
  );
}

function payerName(payment: Together): string {
  return payment.payer.display_name ?? "A former member";
}

/** What the groups the current user takes part in spent, a bar for each month. */
function SpendingByMonth() {
  const { workspace } = useWorkspace();
  const from = `${monthsBefore(localDate(new Date().toISOString()).slice(0, 7), MONTHS)}-01`;
  const { load } = useLoad<WorkspaceReport>(`/workspaces/${workspace.id}/reports/workspace?from=${from}`);
  return (
    <section className="stack" aria-label="Workspace spending">
      <div className="head">
        <h2 className="grow">Workspace spending</h2>
        <Link href={`/workspaces/${workspace.id}/reports/workspace`}>See reports</Link>
      </div>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.totals.expense_count === 0 ? (
          <p className="muted">No expenses in the last {MONTHS} months.</p>
        ) : (
          <MonthBars
            label="Spending by month"
            currency={load.data.currency}
            rows={chartMonths(load.data.by_month, load.data.from, load.data.to, MONTHS)}
          />
        ))}
    </section>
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
