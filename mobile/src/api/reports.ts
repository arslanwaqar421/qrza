/**
 * Personal and group reports (API spec 11.3) as the signed-in user. Amounts are
 * decimal text in `currency`; a `net` is signed.
 */

import { session } from "../auth/session";
import { segment } from "./http";

/** Expense days, both ends included; a side left out is chosen by the server. */
export type ReportPeriod = { from?: string; to?: string };

export type PaidShare = { paid: string; share: string; net: string };
export type Spent = { expense_count: number; amount: string };
export type ReportCategory = { id: string; name: string | null };

/** `month` is YYYY-MM. */
export type MonthPaidShare = PaidShare & { month: string };
export type CategoryPaidShare = PaidShare & { category: ReportCategory };
export type PersonPaidShare = PaidShare & {
  person: { id: string; display_name: string | null };
};
export type MonthSpent = Spent & { month: string };
export type CategorySpent = Spent & { category: ReportCategory };

type Report = { from: string; to: string; currency: string };

export type PersonalReport = Report & {
  totals: PaidShare;
  by_month: MonthPaidShare[];
  by_category: CategoryPaidShare[];
  /** Payments completed in the period. */
  settled: { paid: string; received: string };
  /** Open now, whatever the period; positive `net` when others owe you more. */
  outstanding: { owed_to_me: string; i_owe: string; net: string };
};

export type GroupReport = Report & {
  group_id: string;
  totals: Spent;
  by_month: MonthSpent[];
  by_category: CategorySpent[];
  people: PersonPaidShare[];
};

const reportsPath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/reports`;

/** Only the dates that are set; `oversight` is never asked for. */
const periodQuery = ({ from, to }: ReportPeriod) => ({
  ...(from ? { from } : {}),
  ...(to ? { to } : {}),
});

export function getPersonalReport(
  workspaceId: string,
  period: ReportPeriod,
  signal?: AbortSignal,
): Promise<PersonalReport> {
  return session.authorized<PersonalReport>(`${reportsPath(workspaceId)}/personal`, {
    query: periodQuery(period),
    signal,
  });
}

export function getGroupReport(
  workspaceId: string,
  groupId: string,
  period: ReportPeriod,
  signal?: AbortSignal,
): Promise<GroupReport> {
  return session.authorized<GroupReport>(
    `${reportsPath(workspaceId)}/groups/${segment(groupId)}`,
    { query: periodQuery(period), signal },
  );
}
