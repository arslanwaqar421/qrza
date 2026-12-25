/** The period, query and month text of the report pages. */

/** The longest period a report covers, both ends counted (backend MAX_DAYS). */
export const MAX_REPORT_DAYS = 366;

/** Calendar days as YYYY-MM-DD from the date inputs; "" leaves that end to the server. */
export interface ReportPeriod {
  from: string;
  to: string;
}

export const NO_PERIOD: ReportPeriod = { from: "", to: "" };

/** The report's query string, "?" included, or "" when there is nothing to send. */
export function reportQuery(period: ReportPeriod, oversight = false): string {
  const query = new URLSearchParams();
  if (period.from) query.set("from", period.from);
  if (period.to) query.set("to", period.to);
  if (oversight) query.set("oversight", "true");
  const text = query.toString();
  return text ? `?${text}` : "";
}

/** Why the form refuses a period, or null. One date alone is for the server to judge. */
export function periodError({ from, to }: ReportPeriod): string | null {
  if (!from || !to) return null;
  // Counted in UTC, so a clock change in the viewer's time zone can't add or lose a day.
  const days = (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000 + 1;
  if (days < 1) return "The end date must not be before the start date.";
  if (days > MAX_REPORT_DAYS) return `A report covers at most ${MAX_REPORT_DAYS} days, counting both ends.`;
  return null;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12" as "Dec 2026", from the text alone; anything else is returned as it is. */
export function monthLabel(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  const name = match && MONTHS[Number(match[2]) - 1];
  return match && name ? `${name} ${match[1]}` : month;
}

export interface MonthAmount {
  /** "2026-12" */
  month: string;
  amount: string;
}

/** The first month a chart of ``count`` months up to ``last`` ("2026-12") shows. */
export function monthsBefore(last: string, count: number): string {
  const [year, month] = last.split("-").map(Number);
  const index = year * 12 + (month - 1) - (count - 1);
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
}

/**
 * A report's months for a chart: every month up to ``to``, with zero for those the
 * report leaves out. It starts at the first month with anything in it, but shows at
 * least ``atLeast`` months, as far back as ``from`` allows.
 */
export function chartMonths(rows: MonthAmount[], from: string, to: string, atLeast = 6): MonthAmount[] {
  const amounts = new Map(rows.map((row) => [row.month, row.amount]));
  const last = to.slice(0, 7);
  const first = [monthsBefore(last, atLeast), ...amounts.keys()].sort()[0];
  const start = first < from.slice(0, 7) ? from.slice(0, 7) : first;
  const months: MonthAmount[] = [];
  for (let month = last; month >= start; month = monthsBefore(month, 2)) {
    months.unshift({ month, amount: amounts.get(month) ?? "0" });
  }
  return months;
}
