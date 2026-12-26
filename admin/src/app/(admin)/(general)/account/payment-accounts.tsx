"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ProviderLogo } from "@/components/provider-logo";
import { RevealNumber } from "@/components/reveal-number";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import type { PaymentAccount, PaymentProvider } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";

/** Field limits of the API (payment_accounts domain model). */
const TITLE_MIN = 2;
const TITLE_MAX = 100;
const NICKNAME_MAX = 40;
const NUMBER_MAX = 64;

/** The signed-in user's payment accounts: where others can send them money. */
export function PaymentAccounts() {
  const { load, reload } = useLoad<{ items: PaymentAccount[] }>("/me/payment-accounts");
  const [adding, setAdding] = useState(false);
  return (
    <section className="stack card" aria-label="Payment accounts">
      <h2>Payment accounts</h2>
      <p className="muted">
        People who owe you see these, masked, when they pay you. QRZA only shows where to send money; it never moves
        money.
      </p>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">No payment accounts yet.</p>
        ) : (
          <ul className="list">
            {load.data.items.map((account) => (
              <AccountItem key={account.id} account={account} onChanged={reload} />
            ))}
          </ul>
        ))}
      {adding ? (
        <AddAccount
          onAdded={() => {
            setAdding(false);
            reload();
          }}
          onCancel={() => setAdding(false)}
        />
      ) : (
        <div className="row">
          <button type="button" onClick={() => setAdding(true)}>
            Add a payment account
          </button>
        </div>
      )}
    </section>
  );
}

function accountName(account: PaymentAccount): string {
  return `${account.provider.name} ${account.masked_number}`;
}

function AccountItem({ account, onChanged }: { account: PaymentAccount; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const active = account.status === "active";
  const base = `/me/payment-accounts/${account.id}`;
  const name = accountName(account);

  async function act(action: "set-default" | "deactivate") {
    const sure =
      action === "set-default" ||
      (await dialogs.confirm({
        title: `Deactivate ${name}?`,
        text: "People who owe you won't see it any more.",
        action: "Deactivate",
        stop: true,
      }));
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api<PaymentAccount>(`${base}/${action}`, { method: "POST" });
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="stack card">
      <span className="named">
        <ProviderLogo provider={account.provider} />
        <span>
          <strong>{account.account_title}</strong> · {name}
          {account.nickname && ` · ${account.nickname}`}
          {account.is_default && active && <span className="muted"> · Default</span>}
          {!active && <span className="muted"> (deactivated)</span>}
        </span>
      </span>
      <RevealNumber path={`${base}/reveal`} label={name} ownAccount />
      {editing ? (
        <EditAccount
          account={account}
          onSaved={() => {
            setEditing(false);
            onChanged();
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        active && (
          <div className="row">
            <button type="button" className="secondary" onClick={() => setEditing(true)} disabled={busy}>
              Edit
            </button>
            {!account.is_default && (
              <button type="button" className="secondary" onClick={() => void act("set-default")} disabled={busy}>
                Make default
              </button>
            )}
            <button type="button" className="secondary" onClick={() => void act("deactivate")} disabled={busy}>
              Deactivate
            </button>
          </div>
        )
      )}
      {error !== null && <ErrorText error={error} />}
    </li>
  );
}

/** Title and nickname only: a different number is a new account. */
function EditAccount({
  account,
  onSaved,
  onCancel,
}: {
  account: PaymentAccount;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const title = String(form.get("account_title") ?? "").trim();
    const nickname = String(form.get("nickname") ?? "").trim() || null;
    const changes = {
      ...(title !== account.account_title ? { account_title: title } : {}),
      ...(nickname !== account.nickname ? { nickname } : {}),
    };
    if (Object.keys(changes).length === 0) {
      onCancel();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api<PaymentAccount>(`/me/payment-accounts/${account.id}`, {
        method: "PATCH",
        body: changes,
        ifMatch: `"${account.version}"`,
      });
      onSaved();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label={`Edit ${accountName(account)}`}>
      <label>
        Account title
        <input
          name="account_title"
          required
          minLength={TITLE_MIN}
          maxLength={TITLE_MAX}
          defaultValue={account.account_title}
        />
      </label>
      <label>
        Nickname (optional)
        <input name="nickname" maxLength={NICKNAME_MAX} defaultValue={account.nickname ?? ""} />
      </label>
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy}>
          Save
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function AddAccount({ onAdded, onCancel }: { onAdded: () => void; onCancel: () => void }) {
  const providers = useLoad<{ items: PaymentProvider[] }>("/payment-providers").load;
  const [providerId, setProviderId] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const list = providers.state === "ready" ? providers.data.items : [];
  const provider = list.find((p) => p.id === providerId);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!provider) return;
    const form = new FormData(event.currentTarget);
    const text = (field: string) => String(form.get(field) ?? "").trim();
    const number = text("account_number");
    const iban = text("iban");
    const nickname = text("nickname");
    setBusy(true);
    setError(null);
    try {
      await api<PaymentAccount>("/me/payment-accounts", {
        method: "POST",
        body: {
          provider_id: provider.id,
          account_title: text("account_title"),
          ...(number ? { account_number: number } : {}),
          ...(provider.kind === "bank" && iban ? { iban } : {}),
          ...(nickname ? { nickname } : {}),
        },
      });
      onAdded();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Add a payment account" autoComplete="off">
      {providers.state === "failed" && <ErrorText error={providers.error} />}
      <label>
        Bank or wallet
        <select
          name="provider_id"
          value={providerId}
          onChange={(event) => setProviderId(event.target.value)}
          required
          disabled={providers.state !== "ready"}
        >
          <option value="" disabled>
            {providers.state === "loading" ? "Loading…" : "Choose a bank or wallet"}
          </option>
          {list.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      {provider && (
        <>
          <ProviderLogo provider={provider} />
          <label>
            Account title
            <input name="account_title" required minLength={TITLE_MIN} maxLength={TITLE_MAX} />
            <span className="muted">The name on the account, as the bank or wallet shows it.</span>
          </label>
          {provider.kind === "bank" ? (
            <>
              <label>
                IBAN
                <input name="iban" required maxLength={NUMBER_MAX} placeholder="PK36SCBL0000001123456702" />
              </label>
              <label>
                Account number (optional)
                <input name="account_number" maxLength={NUMBER_MAX} inputMode="numeric" />
              </label>
            </>
          ) : (
            <label>
              Mobile number
              <input name="account_number" required maxLength={NUMBER_MAX} inputMode="tel" placeholder="03XXXXXXXXX" />
            </label>
          )}
          <label>
            Nickname (optional)
            <input name="nickname" maxLength={NICKNAME_MAX} />
          </label>
        </>
      )}
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy || !provider}>
          Add account
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
