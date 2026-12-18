"use client";

import { ErrorText } from "@/components/error-text";
import { useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import type { GroupBalances } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** Who is owed and who owes in the group, from the API's ledger. */
export function Balances({ round }: { round: number }) {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  // ``round`` changes after participant edits, so the balances are read again.
  const { load } = useLoad<GroupBalances>(
    `/workspaces/${workspace.id}/groups/${group.id}/balances${readQuery}`,
    round,
  );

  return (
    <section className="stack">
      <h3>Balances</h3>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && <BalanceTable balances={load.data} />}
    </section>
  );
}

function BalanceTable({ balances }: { balances: GroupBalances }) {
  const rows = balances.items.map((balance) => ({ balance, amount: formatAmount(balance.net) }));
  // Settled people are left out; an amount that can't be read is never.
  const open = rows.filter(({ amount }) => amount === null || amount.sign !== 0);
  if (open.length === 0) return <p className="muted">Everyone is settled up.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>Person</th>
          <th>Balance</th>
        </tr>
      </thead>
      <tbody>
        {open.map(({ balance, amount }) => (
          <tr key={balance.user_id}>
            <td>{balance.display_name ?? "Former participant"}</td>
            {amount === null ? (
              <td className="fail">Can&apos;t be shown</td>
            ) : (
              <td className={amount.sign > 0 ? "ok" : "fail"}>
                {amount.sign > 0 ? "is owed" : "owes"} {balances.currency} {amount.text}
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
