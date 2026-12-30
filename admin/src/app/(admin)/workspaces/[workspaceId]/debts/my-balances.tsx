"use client";

import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { Picture } from "@/components/picture";
import { Totals } from "@/components/totals";
import { formatAmount } from "@/lib/client/money";
import type { MyBalances, Person } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { SettlePerson } from "./settle-person";

/**
 * What others owe the current user and what they owe, across the workspace's groups,
 * with one payment for everything between them and each person.
 */
export function MyBalancesCard({ onRecorded }: { onRecorded?: () => void }) {
  const { workspace } = useWorkspace();
  const { load, reload } = useLoad<MyBalances>(`/workspaces/${workspace.id}/balances/me`);
  const [settling, setSettling] = useState<Person | null>(null);

  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const { currency, owed_to_me, i_owe, net, people } = load.data;
  return (
    <>
      <Totals label="Your balances" currency={currency} owedToMe={owed_to_me} iOwe={i_owe} net={net} />
      {people.length > 0 && (
        <section className="stack" aria-label="People">
          <h2>People</h2>
          <ul className="list">
            {people.map(({ person, net: personNet }) => {
              const amount = formatAmount(personNet);
              return (
                <li key={person.id} className="line">
                  <Picture name={person.display_name} id={person.avatar_id} kind="person" size={2.4} />
                  <span className="grow title">{person.display_name ?? "Former member"}</span>
                  {amount === null ? (
                    <span className="fail">Can&apos;t be shown</span>
                  ) : (
                    <span className="end">
                      <span className="sub">{amount.sign > 0 ? "owes you" : "you owe"}</span>{" "}
                      <span className={amount.sign > 0 ? "amount owed" : "amount owe"}>
                        {currency} {amount.text}
                      </span>
                    </span>
                  )}
                  {amount !== null && workspace.status === "active" && (
                    <button
                      type="button"
                      className="secondary"
                      aria-label={`${amount.sign > 0 ? "Record money from" : "Pay"} ${person.display_name ?? "a former member"}`}
                      onClick={() => setSettling(person)}
                    >
                      {amount.sign > 0 ? "Record" : "Pay"}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {settling && (
        <SettlePerson
          person={settling}
          currency={currency}
          onClose={() => setSettling(null)}
          onRecorded={() => {
            setSettling(null);
            reload();
            onRecorded?.();
          }}
        />
      )}
    </>
  );
}
