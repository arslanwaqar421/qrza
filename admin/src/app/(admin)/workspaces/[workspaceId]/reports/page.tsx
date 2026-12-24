"use client";

import { ErrorText } from "@/components/error-text";
import { ExportReport } from "@/components/export-report";
import {
  amountText,
  categoryName,
  PaidShareTable,
  PeriodForm,
  PeriodLine,
  ReportLinks,
  useReport,
} from "@/components/reports";
import { formatAmount } from "@/lib/client/money";
import { monthLabel } from "@/lib/client/reports";
import type { PersonalReport } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

/** The current user's own report: their paid and share, payments, and what is open now. */
export default function PersonalReportPage() {
  const { workspace } = useWorkspace();
  const { load, apply } = useReport<PersonalReport>(`/workspaces/${workspace.id}/reports/personal`);
  return (
    <section className="stack">
      <ReportLinks />
      <h2>My report</h2>
      <PeriodForm onApply={apply} />
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <>
          <ExportReport scope="personal" from={load.data.from} to={load.data.to} />
          <Figures report={load.data} />
        </>
      )}
    </section>
  );
}

function Figures({ report }: { report: PersonalReport }) {
  const { currency, totals, settled, outstanding } = report;
  const text = (amount: string) => amountText(currency, amount);
  const share = formatAmount(totals.net);
  const net = formatAmount(outstanding.net);
  return (
    <>
      <PeriodLine from={report.from} to={report.to} />
      {report.by_month.length === 0 ? (
        <p className="muted">No expenses of yours in this period.</p>
      ) : (
        <>
          <dl className="facts">
            <dt>Paid</dt>
            <dd>{text(totals.paid)}</dd>
            <dt>Your share</dt>
            <dd>{text(totals.share)}</dd>
            <dt>Net</dt>
            <dd>
              {share === null
                ? "Can't be shown"
                : share.sign === 0
                  ? "You paid exactly your share"
                  : `You paid ${currency} ${share.text} ${share.sign > 0 ? "more" : "less"} than your share`}
            </dd>
          </dl>
          <PaidShareTable
            caption="By month"
            heading="Month"
            currency={currency}
            rows={report.by_month.map((row) => ({ key: row.month, label: monthLabel(row.month), value: row }))}
          />
          <PaidShareTable
            caption="By category"
            heading="Category"
            currency={currency}
            rows={report.by_category.map((row) => ({
              key: row.category.id,
              label: categoryName(row.category),
              value: row,
            }))}
          />
        </>
      )}
      <section className="stack" aria-label="Payments completed in the period">
        <h3>Payments completed in the period</h3>
        <dl className="facts">
          <dt>Paid</dt>
          <dd>{text(settled.paid)}</dd>
          <dt>Received</dt>
          <dd>{text(settled.received)}</dd>
        </dl>
      </section>
      <section className="stack" aria-label="Open now">
        <h3>Open now</h3>
        <p className="muted">Today&apos;s balance, not the period&apos;s.</p>
        <dl className="facts">
          <dt>Owed to you</dt>
          <dd>{text(outstanding.owed_to_me)}</dd>
          <dt>You owe</dt>
          <dd>{text(outstanding.i_owe)}</dd>
          <dt>Net</dt>
          <dd>
            {net === null
              ? "Can't be shown"
              : net.sign === 0
                ? "All square"
                : `${net.sign > 0 ? "You're owed" : "You owe"} ${currency} ${net.text}`}
          </dd>
        </dl>
      </section>
    </>
  );
}
