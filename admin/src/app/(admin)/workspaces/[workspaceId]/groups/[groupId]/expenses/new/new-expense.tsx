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
      {/* This page stays mounted between visits (cacheComponents keeps it in a hidden Activity
          boundary), so ExpenseForm empties itself after a successful create. */}
      <ExpenseForm userId={account.id} />
    </section>
  );
}
