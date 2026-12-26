import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback } from "react";

import {
  getPersonalReport,
  type PaidShare,
  type PersonalReport,
} from "../../../../api/reports";
import { direction, formatAmount, magnitude } from "../../../../data/money";
import { formatMonth } from "../../../../data/reportPeriod";
import { useQuery } from "../../../../data/useQuery";
import { ExportPanel } from "../../../../ui/ExportPanel";
import { Loadable } from "../../../../ui/Loadable";
import {
  PeriodLine,
  ReportByPeriod,
  ReportNote,
  ReportRow,
  Section,
  partOfLargest,
  shareText,
} from "../../../../ui/Report";
import { Screen } from "../../../../ui/Screen";

/** The signed-in person's paid, share and payments in one workspace. */
export default function Reports() {
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  return (
    <Screen>
      <Stack.Screen options={{ title: "Reports" }} />
      <ReportByPeriod
        report={({ from, to }) => (
          <Report workspaceId={workspaceId} from={from} to={to} />
        )}
      />
    </Screen>
  );
}

function Report({
  workspaceId,
  from,
  to,
}: {
  workspaceId: string;
  from?: string;
  to?: string;
}) {
  const load = useCallback(
    (signal: AbortSignal) =>
      getPersonalReport(workspaceId, { from, to }, signal),
    [workspaceId, from, to],
  );
  const query = useQuery(load);
  return (
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={query.data !== undefined}
      onRetry={query.reload}
    >
      {query.data ? (
        <Figures workspaceId={workspaceId} report={query.data} />
      ) : null}
    </Loadable>
  );
}

function Figures({
  workspaceId,
  report,
}: {
  workspaceId: string;
  report: PersonalReport;
}) {
  const { currency, totals, settled, outstanding } = report;
  const money = (amount: string) => formatAmount(amount, currency);
  const breakdown = (key: string, title: string, value: PaidShare, all: PaidShare[]) => {
    const paid = money(value.paid);
    const share = money(value.share);
    const difference = shareText(value.net, currency, "your");
    return (
      <ReportRow
        key={key}
        title={title}
        lines={[`Your share ${share}`, `Paid ${paid}`, difference]}
        part={partOfLargest(
          value.share,
          all.map((item) => item.share),
          currency,
        )}
        label={`${title}: you paid ${paid}, your share was ${share}. ${difference}.`}
      />
    );
  };
  const figure = (title: string, value: string, label: string) => (
    <ReportRow title={title} lines={[value]} label={label} />
  );

  const way = direction(outstanding.net);
  const openNet =
    way === "unknown"
      ? "Balance unavailable"
      : way === "settled"
        ? "All square"
        : `${way === "owed" ? "You get back" : "You owe"} ${money(magnitude(outstanding.net))}`;
  const difference = shareText(totals.net, currency, "your");

  return (
    <>
      <PeriodLine from={report.from} to={report.to} />
      {report.by_month.length === 0 ? (
        <ReportNote>No expenses in this period.</ReportNote>
      ) : (
        <>
          <Section title="Totals">
            {figure(
              "Paid",
              money(totals.paid),
              `You paid ${money(totals.paid)} in this period.`,
            )}
            {figure(
              "Your share",
              money(totals.share),
              `Your share of this period's expenses is ${money(totals.share)}.`,
            )}
            {figure("Net", difference, `${difference} in this period.`)}
          </Section>
          <Section title="By month">
            {report.by_month.map((item) =>
              breakdown(item.month, formatMonth(item.month), item, report.by_month),
            )}
          </Section>
          <Section title="By category">
            {report.by_category.map((item) =>
              breakdown(
                item.category.id,
                item.category.name ?? "Uncategorised",
                item,
                report.by_category,
              ),
            )}
          </Section>
        </>
      )}
      <Section title="Payments completed in this period">
        {figure(
          "Paid",
          money(settled.paid),
          `You paid ${money(settled.paid)} in payments completed in this period.`,
        )}
        {figure(
          "Received",
          money(settled.received),
          `You received ${money(settled.received)} in payments completed in this period.`,
        )}
      </Section>
      <Section title="Open now">
        <ReportNote>
          This is today&apos;s balance, not the period&apos;s.
        </ReportNote>
        {figure(
          "Owed to you",
          money(outstanding.owed_to_me),
          `Owed to you today: ${money(outstanding.owed_to_me)}.`,
        )}
        {figure(
          "You owe",
          money(outstanding.i_owe),
          `You owe ${money(outstanding.i_owe)} today.`,
        )}
        {figure("Net", openNet, `Net balance today: ${openNet}.`)}
      </Section>
      <ExportPanel
        key={`${report.from}_${report.to}`}
        workspaceId={workspaceId}
        scope="personal"
        from={report.from}
        to={report.to}
      />
    </>
  );
}
