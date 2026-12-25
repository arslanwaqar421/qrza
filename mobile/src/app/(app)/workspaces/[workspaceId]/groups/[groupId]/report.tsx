import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback } from "react";

import { getGroupReport, type GroupReport, type Spent } from "../../../../../../api/reports";
import { useSession } from "../../../../../../auth/useSession";
import { formatAmount } from "../../../../../../data/money";
import { formatMonth } from "../../../../../../data/reportPeriod";
import { useQuery } from "../../../../../../data/useQuery";
import { ExportPanel } from "../../../../../../ui/ExportPanel";
import { Loadable } from "../../../../../../ui/Loadable";
import {
  PeriodLine,
  ReportByPeriod,
  ReportNote,
  ReportRow,
  Section,
  partOfLargest,
  shareText,
} from "../../../../../../ui/Report";
import { Screen } from "../../../../../../ui/Screen";

type Ids = { workspaceId: string; groupId: string };

/** What a group spent, and each person's paid and share. */
export default function Report() {
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<Ids>();
  return (
    <Screen>
      <Stack.Screen options={{ title: "Report" }} />
      <ReportByPeriod
        report={({ from, to }) => (
          <Loaded workspaceId={workspaceId} groupId={groupId} from={from} to={to} />
        )}
      />
    </Screen>
  );
}

function Loaded({ workspaceId, groupId, from, to }: Ids & { from?: string; to?: string }) {
  const load = useCallback(
    (signal: AbortSignal) => getGroupReport(workspaceId, groupId, { from, to }, signal),
    [workspaceId, groupId, from, to],
  );
  const query = useQuery(load);
  return (
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={query.data !== undefined}
      onRetry={query.reload}
    >
      {query.data ? <Figures workspaceId={workspaceId} report={query.data} /> : null}
    </Loadable>
  );
}

const count = (expenses: number) => (expenses === 1 ? "1 expense" : `${expenses} expenses`);

function Figures({ workspaceId, report }: { workspaceId: string; report: GroupReport }) {
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { currency, totals } = report;
  const money = (amount: string) => formatAmount(amount, currency);
  const spent = (key: string, title: string, value: Spent, all: { amount: string }[]) => (
    <ReportRow
      key={key}
      title={title}
      lines={[money(value.amount), count(value.expense_count)]}
      part={partOfLargest(
        value.amount,
        all.map((item) => item.amount),
        currency,
      )}
      label={`${title}: ${money(value.amount)} spent in ${count(value.expense_count)}.`}
    />
  );

  return (
    <>
      <PeriodLine from={report.from} to={report.to} />
      {totals.expense_count === 0 ? (
        <ReportNote>No expenses in this period.</ReportNote>
      ) : (
        <>
          <Section title="Totals">
            <ReportRow
              title="Total spent"
              lines={[money(totals.amount)]}
              label={`Total spent in this period: ${money(totals.amount)}.`}
            />
            <ReportRow
              title="Expenses"
              lines={[String(totals.expense_count)]}
              label={`${count(totals.expense_count)} in this period.`}
            />
          </Section>
          <Section title="By month">
            {report.by_month.map((item) =>
              spent(item.month, formatMonth(item.month), item, report.by_month),
            )}
          </Section>
          <Section title="By category">
            {report.by_category.map((item) =>
              spent(
                item.category.id,
                item.category.name ?? "Uncategorised",
                item,
                report.by_category,
              ),
            )}
          </Section>
          <Section title="By person">
            {report.people.map((item) => {
              const isMe = item.person.id === myId;
              const name = isMe ? "You" : (item.person.display_name ?? "Former participant");
              const whose = isMe ? "your" : "their";
              const paid = money(item.paid);
              const share = money(item.share);
              const difference = shareText(item.net, currency, whose);
              return (
                <ReportRow
                  key={item.person.id}
                  title={name}
                  lines={[`Paid ${paid}`, `Share ${share}`, difference]}
                  label={`${name}: paid ${paid}, ${whose} share was ${share}. ${difference}.`}
                />
              );
            })}
          </Section>
        </>
      )}
      <ExportPanel
        key={`${report.from}_${report.to}`}
        workspaceId={workspaceId}
        scope="group"
        groupId={report.group_id}
        from={report.from}
        to={report.to}
      />
    </>
  );
}
