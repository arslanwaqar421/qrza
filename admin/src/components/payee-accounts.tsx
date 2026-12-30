"use client";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ProviderLogo } from "@/components/provider-logo";
import { RevealNumber } from "@/components/reveal-number";
import type { PaymentAccount } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/**
 * Where to send the money: the active payment accounts of the person being
 * paid, masked, each with a reveal. The API shows them only to someone who
 * owes that person (or has a payment to them waiting), never to a Viewer, and
 * audits each reveal.
 */
export function PayeeAccounts({ userId, name }: { userId: string; name: string }) {
  const { workspace } = useWorkspace();
  if (workspace.role === "viewer") {
    return (
      <p className="muted">Ask {name} where to send the money: Viewers can&apos;t see payment accounts.</p>
    );
  }
  return <Accounts userId={userId} name={name} />;
}

function Accounts({ userId, name }: { userId: string; name: string }) {
  const { workspace } = useWorkspace();
  const base = `/workspaces/${workspace.id}/users/${userId}/payment-accounts`;
  const { load } = useLoad<{ items: PaymentAccount[] }>(base);
  return (
    <section className="stack" aria-label={`Payment accounts of ${name}`}>
      <h3>Where to pay {name}</h3>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">{name} hasn&apos;t added a payment account yet.</p>
        ) : (
          <ul className="list">
            {load.data.items.map((account) => {
              const label = `${account.provider.name} ${account.masked_number}`;
              return (
                <li key={account.id} className="stack">
                  <span className="named">
                    <ProviderLogo provider={account.provider} />
                    <span>
                      <strong>{account.account_title}</strong> · {label}
                      {account.is_default && <span className="muted"> · Default</span>}
                    </span>
                  </span>
                  <RevealNumber path={`${base}/${account.id}/reveal`} label={label} />
                </li>
              );
            })}
          </ul>
        ))}
    </section>
  );
}
