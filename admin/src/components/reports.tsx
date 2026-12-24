"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

import { formatAmount } from "@/lib/client/money";
import { canReadWorkspaceReport } from "@/lib/client/permissions";
import { monthLabel, NO_PERIOD, periodError, reportQuery, type ReportPeriod } from "@/lib/client/reports";
import type { CategoryRef, PaidShare, Spent } from "@/lib/client/types";
import { useLoad, type Load } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/**
 * GET a report for the applied period. Every "Apply" or "Clear" reads it again,
 * and a new period or oversight choice shows "loading" until its own answer.
 */
export function useReport<T>(path: string, oversight = false): { load: Load<T>; apply: (period: ReportPeriod) => void } {
  const [request, setRequest] = useState({ period: NO_PERIOD, round: 0 });
  const { load } = useLoad<T>(`${path}${reportQuery(request.period, oversight)}`, request.round);
  const apply = (period: ReportPeriod) => setRequest((previous) => ({ period, round: previous.round + 1 }));
  return { load, apply };
}

/** Owners and Admins switch between their own report and the workspace's. */
export function ReportLinks() {
  const { workspace } = useWorkspace();
  const pathname = usePathname();
  if (!canReadWorkspaceReport(workspace)) return null;
  const base = `/workspaces/${workspace.id}/reports`;
  return (
    <nav className="tabs" aria-label="Reports">
      {[
        { href: base, label: "My report" },
        { href: `${base}/workspace`, label: "Workspace" },
      ].map((link) => (
        <Link key={link.href} href={link.href} aria-current={pathname === link.href ? "page" : undefined}>
          {link.label}
        </Link>
      ))}
    </nav>
  );
}

export function PeriodForm({ onApply }: { onApply: (period: ReportPeriod) => void }) {
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const period = { from: String(form.get("from") ?? ""), to: String(form.get("to") ?? "") };
    const refusal = periodError(period);
    setError(refusal);
    if (refusal === null) onApply(period);
  }

  function clear() {
    setError(null);
    onApply(NO_PERIOD);
  }

  return (
    <form onSubmit={submit} onReset={clear} className="stack card" aria-label="Report period">
      <div className="row">
        <label>
          From
          <input type="date" name="from" />
        </label>
        <label>
          To
          <input type="date" name="to" />
        </label>
      </div>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <div className="row">
        <button type="submit">Apply</button>
        <button type="reset" className="secondary">
          Clear
        </button>
      </div>
    </form>
  );
}

export function PeriodLine({ from, to }: { from: string; to: string }) {
  return (
    <p className="muted">
      Expenses dated {from} to {to}.
    </p>
  );
}

export function amountText(currency: string, decimal: string): string {
  const amount = formatAmount(decimal);
  if (amount === null) return "Can't be shown";
  return `${amount.sign < 0 ? "-" : ""}${currency} ${amount.text}`;
}

/** Paid minus share. Payments are not part of it, so it is never worded as a debt. */
export function paidVersusShare(currency: string, net: string): string {
  const amount = formatAmount(net);
  if (amount === null) return "Can't be shown";
  if (amount.sign === 0) return "Same as share";
  return `${currency} ${amount.text} ${amount.sign > 0 ? "more" : "less"} than share`;
}

export function categoryName(category: CategoryRef): string {
  return category.name ?? "Uncategorised";
}

export interface Row {
  key: string;
  label: string;
  cells: ReactNode[];
}

/** A table with a caption; each row is headed by its first column. */
export function ReportTable({ caption, columns, rows }: { caption: string; columns: string[]; rows: Row[] }) {
  return (
    <table>
      <caption>{caption}</caption>
      <thead>
        <tr>
          {columns.map((column) => (
            <th key={column} scope="col">
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key}>
            <th scope="row">{row.label}</th>
            {row.cells.map((cell, index) => (
              <td key={columns[index + 1]}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const PAID_SHARE_COLUMNS = ["Paid", "Share", "Paid compared with share"];

function paidShareCells(currency: string, value: PaidShare): string[] {
  return [amountText(currency, value.paid), amountText(currency, value.share), paidVersusShare(currency, value.net)];
}

/** A table of paid, share and their difference, one row per month, category or person. */
export function PaidShareTable({
  caption,
  heading,
  currency,
  rows,
}: {
  caption: string;
  heading: string;
  currency: string;
  rows: { key: string; label: string; value: PaidShare }[];
}) {
  return (
    <ReportTable
      caption={caption}
      columns={[heading, ...PAID_SHARE_COLUMNS]}
      rows={rows.map(({ key, label, value }) => ({ key, label, cells: paidShareCells(currency, value) }))}
    />
  );
}

/** Total spent, then by month and by category: the group's and the workspace's reports. */
export function Spending({
  currency,
  totals,
  by_month,
  by_category,
}: {
  currency: string;
  totals: Spent;
  by_month: (Spent & { month: string })[];
  by_category: (Spent & { category: CategoryRef })[];
}) {
  const cells = (value: Spent) => [value.expense_count, amountText(currency, value.amount)];
  return (
    <>
      <dl className="facts">
        <dt>Total spent</dt>
        <dd>{amountText(currency, totals.amount)}</dd>
        <dt>Number of expenses</dt>
        <dd>{totals.expense_count}</dd>
      </dl>
      <ReportTable
        caption="By month"
        columns={["Month", "Expenses", "Amount"]}
        rows={by_month.map((row) => ({ key: row.month, label: monthLabel(row.month), cells: cells(row) }))}
      />
      <ReportTable
        caption="By category"
        columns={["Category", "Expenses", "Amount"]}
        rows={by_category.map((row) => ({ key: row.category.id, label: categoryName(row.category), cells: cells(row) }))}
      />
    </>
  );
}
