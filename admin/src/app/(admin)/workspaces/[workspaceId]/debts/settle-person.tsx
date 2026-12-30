"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { PayeeAccounts } from "@/components/payee-accounts";
import { PaymentFields } from "@/components/payment-fields";
import { useAllPages } from "@/lib/client/all-pages";
import { api, ApiError } from "@/lib/client/api";
import { currencyExponent } from "@/lib/client/currencies";
import { dialogs } from "@/lib/client/dialogs";
import { newIdempotencyKey } from "@/lib/client/ids";
import { formatAmount, fromMinor, toMinor } from "@/lib/client/money";
import { useAccount } from "@/lib/client/session";
import { type Bill, billsBetween, spread, totalOf } from "@/lib/client/together";
import type { Debt, Group, Person, Settlement } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

const ZERO = BigInt(0);

/**
 * Pay one person, or record money from them, for every bill between the two at
 * once: one amount, the oldest bill paid first, all or nothing.
 */
export function SettlePerson({
  person,
  currency,
  onClose,
  onRecorded,
}: {
  person: Person;
  currency: string;
  onClose: () => void;
  onRecorded: () => void;
}) {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const base = `/workspaces/${workspace.id}`;
  const withThem = `${base}/debts?counterparty_id=${person.id}`;
  const open = useAllPages<Debt>(`${withThem}&status=open`);
  const partly = useAllPages<Debt>(`${withThem}&status=partially_settled`);
  const pending = useAllPages<Settlement>(`${base}/settlements?status=pending`);
  const groups = useAllPages<Group>(`${base}/groups`);
  // Which way the money goes when each owes the other; the larger side first.
  const [side, setSide] = useState<"iOwe" | "theyOwe" | null>(null);

  const name = person.display_name ?? "a former member";
  const loads = [open.load, partly.load, pending.load, groups.load];
  const failed = loads.find((load) => load.state === "failed");
  let body = <Loading />;
  let iOwe = true;
  if (failed?.state === "failed") {
    body = <ErrorText error={failed.error} />;
  } else if (
    open.load.state === "ready" &&
    partly.load.state === "ready" &&
    pending.load.state === "ready" &&
    groups.load.state === "ready"
  ) {
    // Nothing can be paid in an archived group, so its bills are left out.
    const archived = new Set(groups.load.data.filter((g) => g.status !== "active").map((g) => g.id));
    const debts = [...open.load.data, ...partly.load.data].filter((debt) => !archived.has(debt.group_id));
    const between = billsBetween(debts, pending.load.data, account.id, person.id);
    iOwe = side !== null ? side === "iOwe" : !between || totalOf(between.iOwe) >= totalOf(between.theyOwe);
    const bills = between === null ? [] : iOwe ? between.iOwe : between.theyOwe;
    const waiting = between === null ? ZERO : between.waiting[iOwe ? "iOwe" : "theyOwe"];
    const otherWay = between === null ? ZERO : totalOf(iOwe ? between.theyOwe : between.iOwe);
    body =
      between === null ? (
        <p className="fail">These debts can&apos;t be shown right now.</p>
      ) : (
        <>
          {bills.length === 0 ? (
            <p className="muted">
              {debts.length > 0
                ? "Payments waiting for confirmation already cover what is owed."
                : "Nothing is left to pay between you two."}
            </p>
          ) : (
            <PersonForm
              key={String(iOwe)}
              person={person}
              name={name}
              iOwe={iOwe}
              bills={bills}
              waiting={waiting}
              currency={currency}
              onSend={() => setSide(iOwe ? "iOwe" : "theyOwe")}
              onStale={() => {
                open.reload();
                partly.reload();
                pending.reload();
              }}
              onRecorded={onRecorded}
            />
          )}
          {otherWay > ZERO && (
            <p className="muted">
              {iOwe
                ? `${name} also owes you ${money(otherWay, currency)}. Record that separately. `
                : `You also owe ${name} ${money(otherWay, currency)}. Record that separately. `}
              <button type="button" className="link" onClick={() => setSide(iOwe ? "theyOwe" : "iOwe")}>
                {iOwe ? `Record money from ${name}` : `Pay ${name}`}
              </button>
            </p>
          )}
        </>
      );
  }
  return (
    <Modal title={iOwe ? `Pay ${name}` : `Money from ${name}`} onClose={onClose}>
      {body}
      <div className="row">
        <button type="button" className="secondary" onClick={onClose}>
          Close
        </button>
      </div>
    </Modal>
  );
}

function PersonForm({
  person,
  name,
  iOwe,
  bills,
  waiting,
  currency,
  onSend,
  onStale,
  onRecorded,
}: {
  person: Person;
  name: string;
  iOwe: boolean;
  bills: Bill[];
  waiting: bigint;
  currency: string;
  onSend: () => void;
  onStale: () => void;
  onRecorded: () => void;
}) {
  const { workspace } = useWorkspace();
  const exponent = currencyExponent(currency);
  const total = totalOf(bills);
  // null means "everything that is left to pay".
  const [amount, setAmount] = useState<string | null>(null);
  const [method, setMethod] = useState("");
  const [note, setNote] = useState("");
  // One key per payment: a retry of the same request is replayed, never recorded twice.
  const [key, setKey] = useState(newIdempotencyKey);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const value = amount ?? fromMinor(total, exponent);
  const units = toMinor(value, exponent);
  const tooMuch = units !== null && units > total;
  const parts = units === null || tooMuch ? [] : spread(units, bills);

  async function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (parts.length === 0 || busy) return;
    setBusy(true);
    setError(null);
    onSend();
    try {
      const { data } = await api<{ data: Settlement[] }>(`/workspaces/${workspace.id}/settlements/batch`, {
        method: "POST",
        body: {
          items: parts.map((part) => ({
            debt_id: part.debtId,
            amount: { amount: fromMinor(part.units, exponent), currency },
          })),
          method,
          ...(note.trim() ? { note: note.trim() } : {}),
        },
        idempotencyKey: key,
      });
      dialogs.toast(
        data[0]?.status === "pending" ? `Recorded. It counts once ${name} confirms it.` : "Payment recorded",
      );
      onRecorded();
    } catch (caught) {
      setError(caught);
      // As in RecordPayment: an earlier try did get through, or what is owed has
      // changed. Any other failure keeps the key, so a retry is replayed.
      if (caught instanceof ApiError && caught.status >= 400 && caught.status < 500) {
        if (caught.code === "idempotency_key_reused") setKey(newIdempotencyKey());
        onStale();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={record} className="stack" aria-label={iOwe ? `Pay ${name}` : `Money from ${name}`}>
      <p>
        {iOwe ? `You owe ${name}` : `${name} owes you`} <strong>{money(total, currency)}</strong>
        {bills.length === 1 ? ` for ${bills[0].title}.` : ` for ${bills.length} bills.`}
      </p>
      {waiting > ZERO && (
        <p className="muted">
          {money(waiting, currency)} more is waiting for {iOwe ? name : "you"} to confirm.
        </p>
      )}
      {iOwe && <PayeeAccounts userId={person.id} name={name} />}
      <PaymentFields
        currency={currency}
        amount={value}
        onAmount={setAmount}
        method={method}
        onMethod={setMethod}
        note={note}
        onNote={setNote}
      />
      {tooMuch && <p className="fail">That&apos;s more than the {money(total, currency)} left to pay.</p>}
      {bills.length > 1 && parts.length > 0 && (
        <section className="stack" aria-label="What it pays">
          <p className="muted">{units === total ? "Pays every bill:" : "Pays the oldest bills first:"}</p>
          <ul className="list">
            {parts.map((part) => (
              <li key={part.debtId} className="line">
                <span className="grow">{part.title}</span>
                <span className="end">
                  <span className="amount">{money(part.units, currency)}</span>
                  {part.units < part.payable && <span className="sub">of {money(part.payable, currency)}</span>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {error !== null && <ErrorText error={error} />}
      <button type="submit" disabled={busy || parts.length === 0}>
        Record payment
      </button>
    </form>
  );
}

function money(units: bigint, currency: string): string {
  return `${currency} ${formatAmount(fromMinor(units, currencyExponent(currency)))?.text ?? "?"}`;
}
