"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

import { CategoryBars, MonthBars } from "@/components/charts";
import { Hero } from "@/components/totals";
import { localDate } from "@/lib/client/dates";
import { formatAmount } from "@/lib/client/money";
import { canReadWorkspaceReport } from "@/lib/client/permissions";
import {
  chartMonths,
  monthLabel,
  monthsBefore,
  NO_PERIOD,
  periodError,
  reportQuery,
  type ReportPeriod,
} from "@/lib/client/reports";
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

/** The usual periods, by how many months they go back. The server's own is the last 12. */
const PERIODS = [
  { months: 1, label: "This month" },
  { months: 3, label: "3 months" },
  { months: 6, label: "6 months" },
  { months: 12, label: "12 months" },
] as const;

function periodOf(months: number): ReportPeriod {
  if (months === 12) return NO_PERIOD;
  const month = localDate(new Date().toISOString()).slice(0, 7);
  return { from: `${monthsBefore(month, months)}-01`, to: "" };
}

/** Which period a report covers: one of the usual ones at a click, or two dates. */
export function PeriodPicker({ onApply }: { onApply: (period: ReportPeriod) => void }) {
  const [chosen, setChosen] = useState<number | "dates">(12);
  return (
    <div className="stack">
      <div className="chips" role="group" aria-label="Period">
        {PERIODS.map(({ months, label }) => (
          <button
            key={months}
            type="button"
            aria-pressed={chosen === months}
            onClick={() => {
              setChosen(months);
              onApply(periodOf(months));
            }}
          >
            {label}
          </button>
        ))}
        <button type="button" aria-pressed={chosen === "dates"} onClick={() => setChosen("dates")}>
          Choose dates
        </button>
      </div>
      {chosen === "dates" && <PeriodForm onApply={onApply} />}
    </div>
  );
}

function PeriodForm({ onApply }: { onApply: (period: ReportPeriod) => void }) {
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const period = { from: String(form.get("from") ?? ""), to: String(form.get("to") ?? "") };
    const refusal = periodError(period);
    setError(refusal);
    if (refusal === null) onApply(period);
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Report period">
      <div className="row dates">
        <label>
          From
          <input type="date" name="from" />
        </label>
        <label>
          To
          <input type="date" name="to" />
        </label>
        <button type="submit">Apply</button>
      </div>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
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
    <div className="scroll">
      <table>
        <caption>{caption}</caption>
        <thead>
          <tr>
            {columns.map((column, index) => (
              <th key={column} scope="col" className={index > 0 ? "number" : undefined}>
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
                <td key={columns[index + 1]} className="number">{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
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

/** Amounts by month beside amounts by category. One month alone needs no chart of months. */
export function SpendingCharts({
  currency,
  from,
  to,
  months,
  categories,
}: {
  currency: string;
  from: string;
  to: string;
  months: { month: string; amount: string }[];
  categories: { category: CategoryRef; amount: string }[];
}) {
  const bars = chartMonths(months, from, to);
  return (
    <div className={bars.length > 1 ? "cols" : undefined}>
      {bars.length > 1 && (
        <section className="stack" aria-label="By month">
          <h2>By month</h2>
          <MonthBars label="Amounts by month" currency={currency} rows={bars} />
        </section>
      )}
      <section className="stack" aria-label="By category">
        <h2>By category</h2>
        <CategoryBars
          label="Amounts by category"
          currency={currency}
          rows={categories.map(({ category, amount }) => ({ key: category.id, name: categoryName(category), amount }))}
        />
      </section>
    </div>
  );
}

/** Total spent, then by month and by category: the group's and the workspace's reports. */
export function Spending({
  currency,
  totals,
  from,
  to,
  by_month,
  by_category,
}: {
  currency: string;
  totals: Spent;
  from: string;
  to: string;
  by_month: (Spent & { month: string })[];
  by_category: (Spent & { category: CategoryRef })[];
}) {
  const cells = (value: Spent) => [value.expense_count, amountText(currency, value.amount)];
  return (
    <>
      <div>
        <p className="lead">Total spent</p>
        <Hero currency={currency} amount={totals.amount} />
        <p className="sub">{totals.expense_count === 1 ? "1 expense" : `${totals.expense_count} expenses`}</p>
      </div>
      <SpendingCharts currency={currency} from={from} to={to} months={by_month} categories={by_category} />
      <details>
        <summary>Exact numbers</summary>
        <div className="stack wide">
          <ReportTable
            caption="By month"
            columns={["Month", "Expenses", "Amount"]}
            rows={by_month.map((row) => ({ key: row.month, label: monthLabel(row.month), cells: cells(row) }))}
          />
          <ReportTable
            caption="By category"
            columns={["Category", "Expenses", "Amount"]}
            rows={by_category.map((row) => ({
              key: row.category.id,
              label: categoryName(row.category),
              cells: cells(row),
            }))}
          />
        </div>
      </details>
    </>
  );
}
