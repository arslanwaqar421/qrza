/**
 * The add and edit expense form: its state, its checks and the request body it
 * makes. Pure, so every rule is tested without a screen.
 *
 * Money never passes through a floating-point number: amounts are read from
 * their text into whole minor units (BigInt), added up as integers, and
 * written back as decimal text. Percentages and shares are read the same way,
 * in ten-thousandths, as the API keeps them.
 */

import {
  DESCRIPTION_MAX,
  type Expense,
  type ExpenseInput,
  MAX_PAYERS,
  MAX_SPLIT_PEOPLE,
  type PayerInput,
  REASON_MAX,
  type SplitMethod,
  type SplitParticipantInput,
  TITLE_MAX,
} from "../api/expenses";
import {
  INTERVAL_MAX,
  LATEST_END,
  type RecurringInput,
  type RecurringRule,
  type Schedule,
  START_AHEAD_DAYS,
} from "../api/recurring";
import { formatAmount } from "./money";
import { cleanMultiline, expenseNotesError, expenseTitleError } from "./textRules";

const ZERO = BigInt(0);
const TEN = BigInt(10);

/** Whole digits an amount may have (below 10**16, as the API keeps it). */
const AMOUNT_WHOLE_DIGITS = 16;
/** Decimals of a percentage or share count. */
const WEIGHT_DECIMALS = 4;
/** Whole digits of a percentage or share count. */
const WEIGHT_WHOLE_DIGITS = 8;
/** 100%, in ten-thousandths of a percent. */
const HUNDRED_PERCENT = BigInt(100) * TEN ** BigInt(WEIGHT_DECIMALS);

/** The first day an expense may have. */
export const EARLIEST_DAY = "2000-01-01";

export type Parsed = { value: bigint; error?: undefined } | { value?: undefined; error: string };

/** Decimal places of a currency's minor unit: none for JPY, two for the others. */
export function currencyDecimals(currency: string): number {
  return currency === "JPY" ? 0 : 2;
}

const NUMBER = /^([0-9]+)(?:\.([0-9]+))?$/;

/** Arabic-Indic (U+0660-0669) and Extended Arabic-Indic (U+06F0-06F9) digits. */
const EASTERN_DIGITS = /[\u0660-\u0669\u06F0-\u06F9]/g;
/** The Arabic decimal separator. */
const ARABIC_DECIMAL = "\u066B";

/**
 * Number text as an Urdu or Arabic keyboard may type it, in ASCII: its digits
 * as 0-9, a single Arabic decimal separator as ".", and a single "," as "."
 * when it can only be a decimal mark (no "." and 1 to `commaDecimals` digits
 * after it, never 3, which reads as thousands). Anything else is left as it
 * is, for the caller to refuse.
 */
export function normalizeNumber(text: string, commaDecimals: number): string {
  let value = text.replace(EASTERN_DIGITS, (digit) => {
    const code = digit.charCodeAt(0);
    return String(code - (code >= 0x06f0 ? 0x06f0 : 0x0660));
  });
  if (value.split(ARABIC_DECIMAL).length === 2 && !value.includes(".")) {
    value = value.replace(ARABIC_DECIMAL, ".");
  }
  const comma = /^([0-9]+),([0-9]+)$/.exec(value);
  if (comma && comma[2].length <= commaDecimals && comma[2].length !== 3) {
    value = `${comma[1]}.${comma[2]}`;
  }
  return value;
}

/** An amount's text as whole minor units of the currency, or why it can't be one. */
export function parseMoney(text: string, currency: string): Parsed {
  const value = normalizeNumber(text.trim(), 2);
  if (!value) return { error: "Enter an amount." };
  const decimals = currencyDecimals(currency);
  const match = NUMBER.exec(value);
  if (!match) {
    if (/[,\u066C\s]/.test(value)) return { error: "Write the amount without commas or spaces." };
    return {
      error: decimals === 0 ? "Enter a whole amount, like 1500." : "Enter an amount like 1500.50.",
    };
  }
  const whole = match[1].replace(/^0+(?=\d)/, "");
  const fraction = match[2] ?? "";
  if (fraction.length > decimals) {
    return {
      error:
        decimals === 0 ? `${currency} amounts have no decimals.` : "Use at most 2 decimal places.",
    };
  }
  if (whole.length > AMOUNT_WHOLE_DIGITS) return { error: "That amount is too large." };
  const units =
    BigInt(whole) * TEN ** BigInt(decimals) + BigInt(fraction.padEnd(decimals, "0") || "0");
  if (units === ZERO) return { error: "Enter an amount above zero." };
  return { value: units };
}

/** Whole minor units as the decimal text the API takes: "1200.50", or "1500" for JPY. */
export function formatMinor(units: bigint, currency: string): string {
  const decimals = currencyDecimals(currency);
  const digits = units.toString().padStart(decimals + 1, "0");
  if (decimals === 0) return digits;
  return `${digits.slice(0, -decimals)}.${digits.slice(-decimals)}`;
}

/** A percentage or share count's text in ten-thousandths, or why it can't be one. */
export function parseWeight(text: string, kind: "percent" | "shares"): Parsed {
  let value = text.trim();
  if (kind === "percent") value = value.replace(/\s*[%\u066A]$/, "");
  value = normalizeNumber(value, WEIGHT_DECIMALS);
  if (!value) {
    return { error: kind === "percent" ? "Enter a percentage." : "Enter a number of shares." };
  }
  const match = NUMBER.exec(value);
  if (!match) {
    return {
      error:
        kind === "percent" ? "Enter a number like 25 or 33.3333." : "Enter a number like 1 or 2.5.",
    };
  }
  const whole = match[1].replace(/^0+(?=\d)/, "");
  const fraction = match[2] ?? "";
  if (fraction.length > WEIGHT_DECIMALS) return { error: "Use at most 4 decimal places." };
  if (whole.length > WEIGHT_WHOLE_DIGITS) return { error: "That number is too large." };
  const scaled =
    BigInt(whole) * TEN ** BigInt(WEIGHT_DECIMALS) + BigInt(fraction.padEnd(WEIGHT_DECIMALS, "0"));
  if (scaled === ZERO) return { error: "Enter a number above zero." };
  return { value: scaled };
}

/** Ten-thousandths as the shortest text the API takes: "33.3333", "50", "2.5". */
export function formatWeight(scaled: bigint): string {
  const digits = scaled.toString().padStart(WEIGHT_DECIMALS + 1, "0");
  const whole = digits.slice(0, -WEIGHT_DECIMALS);
  const fraction = digits.slice(-WEIGHT_DECIMALS).replace(/0+$/, "");
  return fraction ? `${whole}.${fraction}` : whole;
}

// ---------------------------------------------------------------- dates

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** The device's local calendar day, as YYYY-MM-DD (not the UTC day). */
export function localToday(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${String(now.getFullYear()).padStart(4, "0")}-${month}-${day}`;
}

/** A YYYY-MM-DD day moved by whole days, counted on the calendar alone. */
export function shiftDay(day: string, by: number): string {
  const match = DAY.exec(day);
  if (!match) return day;
  const moved = new Date(0);
  // setUTCFullYear, unlike Date.UTC, never reads a year below 100 as 19xx.
  moved.setUTCFullYear(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + by);
  const month = String(moved.getUTCMonth() + 1).padStart(2, "0");
  const date = String(moved.getUTCDate()).padStart(2, "0");
  return `${String(moved.getUTCFullYear()).padStart(4, "0")}-${month}-${date}`;
}

function daysIn(year: number, month: number): number {
  if (month === 2) {
    const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
    return leap ? 29 : 28;
  }
  return [4, 6, 9, 11].includes(month) ? 30 : 31;
}

/** A typed day that isn't a real calendar date. */
function calendarError(value: string): string | undefined {
  const match = DAY.exec(value);
  if (!match) return "Enter the date as YYYY-MM-DD, like 2026-12-18.";
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > daysIn(year, month)) {
    return "That date doesn't exist.";
  }
  return undefined;
}

/** A typed day: a real date from 1 Jan 2000 to tomorrow (by the device's today). */
export function dateError(text: string, today: string): string | undefined {
  const value = text.trim();
  const unreal = calendarError(value);
  if (unreal) return unreal;
  if (value < EARLIEST_DAY) return "Use a date from 1 Jan 2000 onwards.";
  if (value > shiftDay(today, 1)) return "Use a date no later than tomorrow.";
  return undefined;
}

/** A schedule's first day: a real date from today to 366 days ahead. */
export function startDateError(text: string, today: string): string | undefined {
  const value = text.trim();
  const unreal = calendarError(value);
  if (unreal) return unreal;
  if (value < today) return "Use today or a later date.";
  if (value > shiftDay(today, START_AHEAD_DAYS)) return "Use a date within the next year.";
  return undefined;
}

/** A schedule's optional last day: a real date from its first day to 2100. */
export function endDateError(text: string, start: string): string | undefined {
  const value = text.trim();
  if (!value) return undefined;
  const unreal = calendarError(value);
  if (unreal) return unreal;
  if (calendarError(start) === undefined && value < start) {
    return "Use a date on or after the first date.";
  }
  if (value > LATEST_END) return "Use a date no later than 31 Dec 2100.";
  return undefined;
}

/** "Every" as a whole number from 1 to 12, or null. */
function parseInterval(text: string): number | null {
  const value = normalizeNumber(text.trim(), 0);
  if (!/^[0-9]{1,2}$/.test(value)) return null;
  const interval = Number(value);
  return interval >= 1 && interval <= INTERVAL_MAX ? interval : null;
}

// ---------------------------------------------------------------- the form

export type PayerMode = "me" | "other" | "several";
export type DateChoice = "today" | "yesterday" | "other";
/** The split methods that take one input from each person. */
export type InputMethod = Exclude<SplitMethod, "equal">;

export type ExpenseForm = {
  title: string;
  description: string;
  categoryId: string;
  dateChoice: DateChoice;
  /** YYYY-MM-DD, used when dateChoice is "other". */
  dateText: string;
  /** Adding only: "none" adds it now; anything else schedules it. */
  repeat: "none" | RecurringRule;
  /** The first day (YYYY-MM-DD), "every" and the optional last day of a schedule. */
  startText: string;
  intervalText: string;
  endText: string;
  amount: string;
  payerMode: PayerMode;
  /** Who paid, when payerMode is "other"; "" until someone is picked. */
  otherPayer: string;
  /** What each person paid, when payerMode is "several"; empty means nothing. */
  payerAmounts: Record<string, string>;
  splitMethod: SplitMethod;
  /** Who shares it; an edit starts in the saved split's order, and ticking adds at the end. */
  included: string[];
  /** Each person's input, per method, so switching methods keeps what was typed. */
  inputs: Record<InputMethod, Record<string, string>>;
  /** Why it was edited; optional, edits only. */
  reason: string;
};

export type FormContext = {
  currency: string;
  /** The signed-in person. */
  me: string;
  /** Everyone shown on the form, in order: active participants and, when editing, anyone else the expense names. */
  people: readonly string[];
  /** Who is an active participant of the group now; only they can be on an expense. */
  active: ReadonlySet<string>;
  /** The device's today, YYYY-MM-DD. */
  today: string;
};

export type FormErrors = {
  title?: string;
  description?: string;
  category?: string;
  date?: string;
  interval?: string;
  end?: string;
  amount?: string;
  /** About who paid as a whole. */
  payer?: string;
  /** About one payer's amount, by user id. */
  payerAmounts: Record<string, string>;
  /** About the split as a whole. */
  split?: string;
  /** About one person in the split, by user id. */
  splitPeople: Record<string, string>;
  reason?: string;
};

export type Checked =
  // `schedule` is there only when the form repeats or is for a later date.
  | { ok: true; body: ExpenseInput; reason: string | null; schedule?: Schedule }
  | { ok: false; errors: FormErrors; first: string };

/** A value of a record keyed by user id, never an inherited property. */
export function own(record: Record<string, string>, key: string): string {
  return Object.prototype.hasOwnProperty.call(record, key) ? record[key] : "";
}

/** A new expense: I paid it all, split equally among everyone active. */
export function newExpenseForm(people: readonly string[], categoryId: string): ExpenseForm {
  return {
    title: "",
    description: "",
    categoryId,
    dateChoice: "today",
    dateText: "",
    repeat: "none",
    startText: "",
    intervalText: "1",
    endText: "",
    amount: "",
    payerMode: "me",
    otherPayer: "",
    payerAmounts: {},
    splitMethod: "equal",
    included: [...people],
    inputs: { exact: {}, percentage: {}, shares: {} },
    reason: "",
  };
}

/** A weight from the API, in the shortest form; as it came if it can't be read. */
function weightFromApi(text: string | null | undefined): string {
  if (text == null) return "";
  const parsed = parseWeight(text, "shares");
  return parsed.value === undefined ? text : formatWeight(parsed.value);
}

/** The form for editing an expense, filled from it as it was read. */
export function formFromExpense(expense: Expense, me: string, today: string): ExpenseForm {
  const dateChoice: DateChoice =
    expense.expense_date === today
      ? "today"
      : expense.expense_date === shiftDay(today, -1)
        ? "yesterday"
        : "other";
  let payerMode: PayerMode = "several";
  let otherPayer = "";
  if (expense.payers.length === 1) {
    payerMode = expense.payers[0].user_id === me ? "me" : "other";
    if (payerMode === "other") otherPayer = expense.payers[0].user_id;
  }
  const payerAmounts: Record<string, string> = {};
  if (payerMode === "several") {
    for (const payer of expense.payers) payerAmounts[payer.user_id] = payer.amount;
  }
  const inputs: ExpenseForm["inputs"] = { exact: {}, percentage: {}, shares: {} };
  for (const line of expense.splits) {
    if (expense.split_method === "exact") inputs.exact[line.user_id] = line.amount ?? "";
    if (expense.split_method === "percentage") {
      inputs.percentage[line.user_id] = weightFromApi(line.percent);
    }
    if (expense.split_method === "shares") inputs.shares[line.user_id] = weightFromApi(line.shares);
  }
  return {
    title: expense.title,
    description: expense.description ?? "",
    categoryId: expense.category.id,
    dateChoice,
    dateText: dateChoice === "other" ? expense.expense_date : "",
    repeat: "none",
    startText: "",
    intervalText: "1",
    endText: "",
    amount: expense.amount.amount,
    payerMode,
    otherPayer,
    payerAmounts,
    splitMethod: expense.split_method,
    included: expense.splits.map((line) => line.user_id),
    inputs,
    reason: "",
  };
}

/** The day the form names, YYYY-MM-DD. */
export function dayOf(form: Pick<ExpenseForm, "dateChoice" | "dateText">, today: string): string {
  if (form.dateChoice === "today") return today;
  if (form.dateChoice === "yesterday") return shiftDay(today, -1);
  return form.dateText.trim();
}

const NOT_ACTIVE = "No longer in the group, so they can't be on this expense.";

function sumOf(values: bigint[]): bigint {
  return values.reduce((total, value) => total + value, ZERO);
}

/**
 * Check the whole form and, when it's right, build the request body. Each
 * problem is put in app-owned words beside the field it is about.
 */
export function checkExpenseForm(
  form: ExpenseForm,
  context: FormContext,
  options: { withReason?: boolean; keepOrder?: boolean } = {},
): Checked {
  const { currency, me, active } = context;
  const money = (units: bigint) => formatAmount(formatMinor(units, currency), currency);
  const errors: FormErrors = { payerAmounts: {}, splitPeople: {} };

  errors.title = expenseTitleError(form.title, TITLE_MAX);
  errors.description = expenseNotesError(form.description, DESCRIPTION_MAX);
  if (!form.categoryId) errors.category = "Pick a category.";
  let day: string;
  let schedule: Schedule | undefined;
  if (form.repeat === "none") {
    day = dayOf(form, context.today);
    errors.date = dateError(day, context.today);
  } else {
    day = form.startText.trim();
    errors.date = startDateError(day, context.today);
    const repeating = form.repeat !== "once";
    const interval = repeating ? parseInterval(form.intervalText) : 1;
    if (interval === null) errors.interval = `Enter a whole number from 1 to ${INTERVAL_MAX}.`;
    if (repeating) errors.end = endDateError(form.endText, day);
    schedule = {
      rule: form.repeat,
      interval: interval ?? 1,
      start_date: day,
      end_date: repeating ? form.endText.trim() || null : null,
    };
  }
  if (options.withReason) errors.reason = expenseNotesError(form.reason, REASON_MAX);

  const total = parseMoney(form.amount, currency);
  errors.amount = total.error;

  // Who paid.
  const payers: { user_id: string; units: bigint }[] = [];
  if (form.payerMode === "me") {
    if (!active.has(me)) errors.payer = "You aren't in this group, so pick who paid.";
    else if (total.value !== undefined) payers.push({ user_id: me, units: total.value });
  } else if (form.payerMode === "other") {
    if (!form.otherPayer) errors.payer = "Pick who paid.";
    else if (!active.has(form.otherPayer)) errors.payer = NOT_ACTIVE;
    else if (total.value !== undefined)
      payers.push({ user_id: form.otherPayer, units: total.value });
  } else {
    let named = 0;
    let readable = true;
    for (const id of context.people) {
      const text = own(form.payerAmounts, id);
      if (!text.trim()) continue;
      named += 1;
      if (!active.has(id)) {
        errors.payerAmounts[id] = NOT_ACTIVE;
        readable = false;
        continue;
      }
      const paid = parseMoney(text, currency);
      if (paid.error !== undefined) {
        errors.payerAmounts[id] = paid.error;
        readable = false;
      } else {
        payers.push({ user_id: id, units: paid.value });
      }
    }
    if (named === 0) errors.payer = "Enter what each person paid.";
    else if (named > MAX_PAYERS)
      errors.payer = `At most ${MAX_PAYERS} people can pay for one expense.`;
    else if (readable && total.value !== undefined) {
      const paid = sumOf(payers.map((payer) => payer.units));
      if (paid !== total.value) {
        errors.payer = `Payments add up to ${money(paid)}, not ${money(total.value)}.`;
      }
    }
  }

  // Who shares it, and how. Only people shown count: anyone else ticked
  // couldn't be unticked. A new expense lists them in the order shown; an
  // edit keeps the saved split's order, with anyone newly ticked after, so an
  // unchanged edit sends the same split (the order breaks rounding ties).
  const included = options.keepOrder
    ? form.included.filter(
        (id, index) => context.people.includes(id) && form.included.indexOf(id) === index,
      )
    : context.people.filter((id) => form.included.includes(id));
  const participants: SplitParticipantInput[] = [];
  if (included.length === 0) errors.split = "Pick at least one person to share it.";
  else if (included.length > MAX_SPLIT_PEOPLE) {
    errors.split = `At most ${MAX_SPLIT_PEOPLE} people can share one expense.`;
  }
  const method = form.splitMethod;
  const units: bigint[] = [];
  let readable = true;
  for (const id of included) {
    if (!active.has(id)) {
      errors.splitPeople[id] = `${NOT_ACTIVE.replace(/\.$/, "")}: untick them.`;
      readable = false;
      continue;
    }
    if (method === "equal") {
      participants.push({ user_id: id });
      continue;
    }
    const text = own(form.inputs[method], id);
    const parsed =
      method === "exact"
        ? parseMoney(text, currency)
        : parseWeight(text, method === "percentage" ? "percent" : "shares");
    if (parsed.error !== undefined) {
      errors.splitPeople[id] = parsed.error;
      readable = false;
      continue;
    }
    units.push(parsed.value);
    if (method === "exact")
      participants.push({ user_id: id, amount: formatMinor(parsed.value, currency) });
    else if (method === "percentage")
      participants.push({ user_id: id, percent: formatWeight(parsed.value) });
    else participants.push({ user_id: id, shares: formatWeight(parsed.value) });
  }
  if (!errors.split && readable && included.length > 0) {
    if (method === "exact" && total.value !== undefined) {
      const shared = sumOf(units);
      if (shared !== total.value) {
        errors.split = `Amounts add up to ${money(shared)}, not ${money(total.value)}.`;
      }
    }
    if (method === "percentage") {
      const shared = sumOf(units);
      if (shared !== HUNDRED_PERCENT) {
        errors.split = `Percentages add up to ${formatWeight(shared)}%, not 100%.`;
      }
    }
  }

  // In the order the form shows them.
  const first =
    errors.title ??
    errors.amount ??
    errors.category ??
    errors.date ??
    errors.interval ??
    errors.end ??
    errors.description ??
    errors.payer ??
    Object.values(errors.payerAmounts)[0] ??
    errors.split ??
    Object.values(errors.splitPeople)[0] ??
    errors.reason;
  if (first !== undefined) return { ok: false, errors, first };
  // An unreadable amount always has an error, so this only narrows the type.
  if (total.value === undefined) return { ok: false, errors, first: "Enter an amount." };

  const body: ExpenseInput = {
    title: form.title.trim(),
    description: cleanMultiline(form.description) || null,
    category_id: form.categoryId,
    expense_date: day,
    amount: { amount: formatMinor(total.value, currency), currency },
    payers: payers.map(
      (payer): PayerInput => ({
        user_id: payer.user_id,
        amount: formatMinor(payer.units, currency),
      }),
    ),
    split: { method, participants },
  };
  const reason = options.withReason ? cleanMultiline(form.reason) || null : null;
  return schedule ? { ok: true, body, reason, schedule } : { ok: true, body, reason };
}

/** What creating a schedule sends: the checked body without its date, and the schedule. */
export function recurringInputOf(body: ExpenseInput, schedule: Schedule): RecurringInput {
  const { expense_date: _, ...template } = body;
  return { template, ...schedule };
}

/** The money part of a checked body, for a split preview. */
export function ledgerOf(body: ExpenseInput): Pick<ExpenseInput, "amount" | "payers" | "split"> {
  return { amount: body.amount, payers: body.payers, split: body.split };
}
