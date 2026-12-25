"use client";

import { ErrorText } from "@/components/error-text";
import { Named } from "@/components/picture";
import { formatAmount } from "@/lib/client/money";
import type { MyBalances } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** What others owe the current user and what they owe, across the workspace's groups. */
export function MyBalancesCard() {
  const { workspace } = useWorkspace();
  const { load } = useLoad<MyBalances>(`/workspaces/${workspace.id}/balances/me`);

  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const balances = load.data;
  const text = (amount: string) => formatAmount(amount)?.text ?? "?";
  const net = formatAmount(balances.net);
  return (
    <section className="stack" aria-label="Your balances">
      <dl className="facts">
        <dt>Owed to you</dt>
        <dd>
          {balances.currency} {text(balances.owed_to_me)}
        </dd>
        <dt>You owe</dt>
        <dd>
          {balances.currency} {text(balances.i_owe)}
        </dd>
        <dt>Net</dt>
        <dd className={net && net.sign < 0 ? "fail" : net && net.sign > 0 ? "ok" : undefined}>
          {net === null
            ? "Can't be shown"
            : net.sign === 0
              ? "All square"
              : `${net.sign > 0 ? "You're owed" : "You owe"} ${balances.currency} ${net.text}`}
        </dd>
      </dl>
      {balances.people.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Person</th>
              <th>Across groups</th>
            </tr>
          </thead>
          <tbody>
            {balances.people.map(({ person, net: personNet }) => {
              const amount = formatAmount(personNet);
              return (
                <tr key={person.id}>
                  <td>
                    <Named name={person.display_name} id={person.avatar_id} kind="person">
                      {person.display_name ?? "Former member"}
                    </Named>
                  </td>
                  {amount === null ? (
                    <td className="fail">Can&apos;t be shown</td>
                  ) : (
                    <td className={amount.sign > 0 ? "ok" : "fail"}>
                      {amount.sign > 0 ? "owes you" : "you owe"} {balances.currency} {amount.text}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <p className="muted">Paying still settles specific debts, listed below.</p>
    </section>
  );
}
