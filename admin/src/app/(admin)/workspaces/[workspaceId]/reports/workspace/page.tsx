"use client";

import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { ExportReport } from "@/components/export-report";
import { PageLoading } from "@/components/loading";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { amountText, PeriodPicker, PeriodLine, ReportLinks, Spending, useReport } from "@/components/reports";
import { canReadWorkspaceReport } from "@/lib/client/permissions";
import type { WorkspaceReport } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

/** The workspace's report, for its Owner and Admins. */
export default function WorkspaceReportPage() {
  const { workspace } = useWorkspace();
  if (!canReadWorkspaceReport(workspace)) {
    return <p className="muted">Only the workspace Owner and Admins can read the workspace report.</p>;
  }
  return <Report />;
}

function Report() {
  const { workspace } = useWorkspace();
  // Opt-in: each read through oversight is recorded in the audit log.
  const [include, setInclude] = useState(false);
  const oversight = include && workspace.oversight_enabled;
  const { load, apply } = useReport<WorkspaceReport>(`/workspaces/${workspace.id}/reports/workspace`, oversight);
  return (
    <section className="stack wide">
      <h1>Reports</h1>
      <ReportLinks />
      <p className="muted">
        {oversight ? "Covers every group in the workspace." : "Covers the groups you take part in."}
      </p>
      {workspace.oversight_enabled && (
        <div className="stack">
          <label className="row">
            <input
              type="checkbox"
              checked={include}
              onChange={(event) => setInclude(event.target.checked)}
              aria-describedby="oversight-help"
            />
            Include groups I&apos;m not in
          </label>
          <p id="oversight-help" className="muted">
            Reads those groups through oversight. Each view is recorded in the audit log.
          </p>
        </div>
      )}
      <PeriodPicker onApply={apply} />
      {load.state === "loading" && <PageLoading />}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" && (
        <>
          <Figures report={load.data} />
          <ExportReport scope="workspace" from={load.data.from} to={load.data.to} oversight={oversight} />
        </>
      )}
    </section>
  );
}

function Figures({ report }: { report: WorkspaceReport }) {
  return (
    <>
      <PeriodLine from={report.from} to={report.to} />
      {report.totals.expense_count === 0 ? (
        <p className="muted">No expenses in this period.</p>
      ) : (
        <Spending {...report} />
      )}
      <dl className="facts">
        <dt>Open balances now</dt>
        <dd>{amountText(report.currency, report.open_balances)}</dd>
      </dl>
    </>
  );
}
