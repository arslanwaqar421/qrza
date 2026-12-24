"use client";

import { ErrorText } from "@/components/error-text";
import { ExportReport } from "@/components/export-report";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { PaidShareTable, PeriodForm, PeriodLine, Spending, useReport } from "@/components/reports";
import { useGroup } from "@/lib/client/group";
import type { GroupReport as Report } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

/** The group's spending and each person's paid and share, for anyone who can open the group. */
export function GroupReport() {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const { load, apply } = useReport<Report>(`/workspaces/${workspace.id}/reports/groups/${group.id}`, oversight);
  return (
    <section className="stack" aria-label="Group report">
      <h3>Report</h3>
      <PeriodForm onApply={apply} />
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" && (
        <>
          <ExportReport
            scope="group"
            from={load.data.from}
            to={load.data.to}
            groupId={group.id}
            oversight={oversight}
          />
          <Figures report={load.data} />
        </>
      )}
    </section>
  );
}

function Figures({ report }: { report: Report }) {
  return (
    <>
      <PeriodLine from={report.from} to={report.to} />
      {report.totals.expense_count === 0 ? (
        <p className="muted">No expenses in this period.</p>
      ) : (
        <>
          <Spending {...report} />
          <PaidShareTable
            caption="By person"
            heading="Person"
            currency={report.currency}
            rows={report.people.map((row) => ({
              key: row.person.id,
              label: row.person.display_name ?? "Former participant",
              value: row,
            }))}
          />
        </>
      )}
    </>
  );
}
