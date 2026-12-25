"use client";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Picture } from "@/components/picture";
import { useGroup } from "@/lib/client/group";
import { formatAmount } from "@/lib/client/money";
import type { GroupBalances } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** Who is owed and who owes in the group, from the API's ledger. */
export function Balances({ round }: { round: number }) {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  // ``round`` changes after an expense is added, so the balances are read again.
  const { load } = useLoad<GroupBalances>(
    `/workspaces/${workspace.id}/groups/${group.id}/balances${readQuery}`,
    round,
  );

  return (
    <section className="stack" aria-label="Balances">
      <h2>Balances</h2>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && <BalanceList balances={load.data} />}
    </section>
  );
}

function BalanceList({ balances }: { balances: GroupBalances }) {
  const rows = balances.items.map((balance) => ({ balance, amount: formatAmount(balance.net) }));
  // Settled people are left out; an amount that can't be read is never.
  const open = rows.filter(({ amount }) => amount === null || amount.sign !== 0);
  if (open.length === 0) return <p className="muted">Everyone is settled up.</p>;
  return (
    <ul className="list">
      {open.map(({ balance, amount }) => (
        <li key={balance.user_id} className="line">
          <Picture name={balance.display_name} id={null} kind="person" size={2.4} />
          <span className="grow title">{balance.display_name ?? "Former participant"}</span>
          {amount === null ? (
            <span className="fail">Can&apos;t be shown</span>
          ) : (
            <span className="end">
              <span className="sub">{amount.sign > 0 ? "is owed" : "owes"}</span>{" "}
              <span className={amount.sign > 0 ? "amount owed" : "amount owe"}>
                {balances.currency} {amount.text}
              </span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
