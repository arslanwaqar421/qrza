/** The report screens' periods and month names. Pure, and counted on the calendar alone. */

import type { ReportPeriod } from "../api/reports";
import { dateError, localToday, shiftDay } from "./expenseForm";

export type PeriodChoice = "year" | "this_month" | "last_month" | "custom";

export const PERIOD_OPTIONS = [
  { value: "year", label: "Last 12 months" },
  { value: "this_month", label: "This month" },
  { value: "last_month", label: "Last month" },
  { value: "custom", label: "Custom" },
] as const satisfies readonly { value: PeriodChoice; label: string }[];

/** The API's longest period, counting both ends. */
export const MAX_REPORT_DAYS = 366;

/** A preset's dates. "year" sends none, so the server picks its last 366 days. */
export function presetPeriod(
  choice: Exclude<PeriodChoice, "custom">,
  today: string = localToday(),
): ReportPeriod {
  if (choice === "year") return {};
  const first = `${today.slice(0, 7)}-01`;
  if (choice === "this_month") return { from: first, to: today };
  const last = shiftDay(first, -1);
  return { from: `${last.slice(0, 7)}-01`, to: last };
}

export type CustomPeriod =
  | { ok: true; period: Required<ReportPeriod> }
  | { ok: false; fromError?: string; toError?: string };

/** The two typed days of a custom period, or what is wrong with each field. */
export function checkCustomPeriod(
  fromText: string,
  toText: string,
  today: string = localToday(),
): CustomPeriod {
  const from = fromText.trim();
  const to = toText.trim();
  const fromError = dateError(from, today);
  const toError = dateError(to, today);
  if (fromError || toError) return { ok: false, fromError, toError };
  if (to < from) return { ok: false, toError: "The end date can't be before the start date." };
  if (to > shiftDay(from, MAX_REPORT_DAYS - 1)) {
    return { ok: false, toError: `Choose at most ${MAX_REPORT_DAYS} days.` };
  }
  return { ok: true, period: { from, to } };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/**
 * A month from the API ("2026-12") as "Dec 2026", read from its parts so no
 * time zone can move it. Anything else is shown as it came.
 */
export function formatMonth(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  const name = match ? MONTHS[Number(match[2]) - 1] : undefined;
  return match && name ? `${name} ${match[1]}` : month;
}
