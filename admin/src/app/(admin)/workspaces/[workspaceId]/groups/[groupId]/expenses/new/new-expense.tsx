"use client";

import { useCanRecordExpense } from "@/lib/client/group";
import { useAccount } from "@/lib/client/session";

import { ExpenseForm } from "../expense-form";

export function NewExpense() {
  const account = useAccount();
  if (!useCanRecordExpense()) return <p className="muted">You can&apos;t add expenses to this group.</p>;
  return (
    <section className="stack">
      <h3>Add an expense</h3>
      <ExpenseForm userId={account.id} />
    </section>
  );
}
