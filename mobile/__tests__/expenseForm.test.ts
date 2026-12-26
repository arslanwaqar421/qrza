import type { Expense } from "../src/api/expenses";
import {
  checkExpenseForm,
  currencyDecimals,
  dateError,
  dayOf,
  type ExpenseForm,
  type FormContext,
  formatMinor,
  formatWeight,
  formFromExpense,
  ledgerOf,
  localToday,
  newExpenseForm,
  normalizeNumber,
  own,
  parseMoney,
  parseWeight,
  recurringInputOf,
  shiftDay,
} from "../src/data/expenseForm";

const people = ["u1", "u3", "u9"];

function context(extra: Partial<FormContext> = {}): FormContext {
  return {
    currency: "PKR",
    me: "u1",
    people,
    active: new Set(people),
    today: "2026-12-18",
    ...extra,
  };
}

function form(extra: Partial<ExpenseForm> = {}): ExpenseForm {
  return { ...newExpenseForm(people, "c1"), title: "Dinner", amount: "1500", ...extra };
}

function failure(result: ReturnType<typeof checkExpenseForm>) {
  if (result.ok) throw new Error("expected the form to be refused");
  return result;
}

function success(result: ReturnType<typeof checkExpenseForm>) {
  if (!result.ok) throw new Error(`expected the form to pass: ${result.first}`);
  return result;
}

describe("money text", () => {
  it("reads amounts as whole minor units, never as floats", () => {
    expect(parseMoney("1500", "PKR").value).toBe(BigInt(150000));
    expect(parseMoney(" 0.1 ", "PKR").value).toBe(BigInt(10));
    expect(parseMoney("0.07", "USD").value).toBe(BigInt(7));
    expect(parseMoney("007.5", "PKR").value).toBe(BigInt(750));
    expect(parseMoney("9999999999999999.99", "PKR").value).toBe(BigInt("999999999999999999"));
    expect(parseMoney("1500", "JPY").value).toBe(BigInt(1500));
  });

  it("writes minor units back as the API's decimal text", () => {
    expect(formatMinor(BigInt(150000), "PKR")).toBe("1500.00");
    expect(formatMinor(BigInt(7), "USD")).toBe("0.07");
    expect(formatMinor(BigInt(0), "PKR")).toBe("0.00");
    expect(formatMinor(BigInt(1500), "JPY")).toBe("1500");
    expect(formatMinor(BigInt("999999999999999999"), "PKR")).toBe("9999999999999999.99");
    // 0.1 + 0.2 in floats is 0.30000000000000004; in units it is exact.
    const sum =
      (parseMoney("0.1", "PKR").value ?? BigInt(0)) + (parseMoney("0.2", "PKR").value ?? BigInt(0));
    expect(formatMinor(sum, "PKR")).toBe("0.30");
  });

  it("knows each currency's decimals", () => {
    expect(currencyDecimals("JPY")).toBe(0);
    expect(currencyDecimals("PKR")).toBe(2);
    expect(currencyDecimals("USD")).toBe(2);
  });

  it.each([
    ["", "PKR", "Enter an amount."],
    ["   ", "PKR", "Enter an amount."],
    ["0", "PKR", "Enter an amount above zero."],
    ["0.00", "PKR", "Enter an amount above zero."],
    ["1,500", "PKR", "Write the amount without commas or spaces."],
    ["1 500", "PKR", "Write the amount without commas or spaces."],
    ["-5", "PKR", "Enter an amount like 1500.50."],
    ["1e3", "PKR", "Enter an amount like 1500.50."],
    [".5", "PKR", "Enter an amount like 1500.50."],
    ["5.", "PKR", "Enter an amount like 1500.50."],
    ["1,500.00", "PKR", "Write the amount without commas or spaces."],
    ["١,٥٠٠", "PKR", "Write the amount without commas or spaces."],
    ["١٬٥٠٠", "PKR", "Write the amount without commas or spaces."],
    ["1,5,0", "PKR", "Write the amount without commas or spaces."],
    ["1,555", "PKR", "Write the amount without commas or spaces."],
    ["1٫5٫0", "PKR", "Enter an amount like 1500.50."],
    ["1٫5.0", "PKR", "Enter an amount like 1500.50."],
    ["١٥٠٠.١٢٣", "PKR", "Use at most 2 decimal places."],
    ["1.555", "PKR", "Use at most 2 decimal places."],
    ["10000000000000000", "PKR", "That amount is too large."],
    ["1500.5", "JPY", "JPY amounts have no decimals."],
    ["abc", "JPY", "Enter a whole amount, like 1500."],
  ])("refuses %p in %s", (text, currency, message) => {
    expect(parseMoney(text, currency)).toEqual({ error: message });
  });

  it("reads the digits and decimal marks an Urdu or Arabic keyboard types", () => {
    // Arabic-Indic and Extended Arabic-Indic (Urdu) digits.
    expect(parseMoney("١٥٠٠", "PKR").value).toBe(BigInt(150000));
    expect(parseMoney("۱۵۰۰", "PKR").value).toBe(BigInt(150000));
    expect(parseMoney("٠١٢٣٤٥٦٧٨٩", "JPY").value).toBe(BigInt(123456789));
    expect(parseMoney("۰۱۲۳۴۵۶۷۸۹", "JPY").value).toBe(BigInt(123456789));
    // The Arabic decimal separator, and a comma that can only be decimals.
    expect(parseMoney("١٥٠٠٫٥٠", "PKR").value).toBe(BigInt(150050));
    expect(parseMoney("1500٫5", "PKR").value).toBe(BigInt(150050));
    expect(parseMoney("1500,50", "PKR").value).toBe(BigInt(150050));
    expect(parseMoney("۱۵۰۰,۵", "PKR").value).toBe(BigInt(150050));
    // Weights take up to 4 decimals after a comma, but never 3 (thousands).
    expect(parseWeight("33,3333", "percent").value).toBe(BigInt(333333));
    expect(parseWeight("٣٣٫٣٣٣٣٪", "percent").value).toBe(BigInt(333333));
    expect(parseWeight("۲,۵", "shares").value).toBe(BigInt(25000));
    expect(parseWeight("1,25", "shares").value).toBe(BigInt(12500));
    expect(parseWeight("1,500", "shares")).toEqual({ error: "Enter a number like 1 or 2.5." });
    expect(parseWeight("1,50000", "shares")).toEqual({ error: "Enter a number like 1 or 2.5." });
    expect(parseWeight("1,500.5", "percent")).toEqual({
      error: "Enter a number like 25 or 33.3333.",
    });
    // Only ASCII is ever sent.
    expect(normalizeNumber("١٢٣٫٤", 2)).toBe("123.4");
    expect(normalizeNumber("1,500", 4)).toBe("1,500");
  });

  it("sends Urdu digits to the API as ASCII", () => {
    const { body } = success(
      checkExpenseForm(
        form({
          amount: "۱۵۰۰٫۵۰",
          splitMethod: "shares",
          inputs: { exact: {}, percentage: {}, shares: { u1: "۲", u3: "١,٥", u9: "1" } },
        }),
        context(),
      ),
    );
    expect(body.amount).toEqual({ amount: "1500.50", currency: "PKR" });
    expect(body.payers).toEqual([{ user_id: "u1", amount: "1500.50" }]);
    expect(body.split.participants).toEqual([
      { user_id: "u1", shares: "2" },
      { user_id: "u3", shares: "1.5" },
      { user_id: "u9", shares: "1" },
    ]);
    expect(JSON.stringify(body)).toMatch(/^[\x20-\x7e]*$/);
  });

  it("reads percentages and shares in ten-thousandths", () => {
    expect(parseWeight("33.3333", "percent").value).toBe(BigInt(333333));
    expect(parseWeight("50%", "percent").value).toBe(BigInt(500000));
    expect(parseWeight("2.5", "shares").value).toBe(BigInt(25000));
    expect(parseWeight("99999999.9999", "shares").value).toBe(BigInt("999999999999"));
    expect(formatWeight(BigInt(333333))).toBe("33.3333");
    expect(formatWeight(BigInt(500000))).toBe("50");
    expect(formatWeight(BigInt(25000))).toBe("2.5");
    expect(formatWeight(BigInt(1))).toBe("0.0001");
  });

  it.each([
    ["", "percent", "Enter a percentage."],
    ["", "shares", "Enter a number of shares."],
    ["0", "shares", "Enter a number above zero."],
    ["0.0000", "percent", "Enter a number above zero."],
    ["1.23456", "percent", "Use at most 4 decimal places."],
    ["123456789", "shares", "That number is too large."],
    ["-1", "shares", "Enter a number like 1 or 2.5."],
    ["half", "percent", "Enter a number like 25 or 33.3333."],
  ] as const)("refuses the weight %p (%s)", (text, kind, message) => {
    expect(parseWeight(text, kind)).toEqual({ error: message });
  });
});

describe("dates", () => {
  it("takes today from the device's local calendar", () => {
    // 23:30 local on 18 Dec is still the 18th, whatever the UTC day.
    expect(localToday(new Date(2026, 11, 18, 23, 30))).toBe("2026-12-18");
    expect(localToday(new Date(2026, 0, 1, 0, 5))).toBe("2026-01-01");
  });

  it("moves across months, years and leap days", () => {
    expect(shiftDay("2026-01-01", -1)).toBe("2025-12-31");
    expect(shiftDay("2026-12-31", 1)).toBe("2027-01-01");
    expect(shiftDay("2024-03-01", -1)).toBe("2024-02-29");
    expect(shiftDay("2000-01-01", -1)).toBe("1999-12-31");
  });

  it("names today, yesterday or the day typed", () => {
    expect(dayOf({ dateChoice: "today", dateText: "" }, "2026-12-18")).toBe("2026-12-18");
    expect(dayOf({ dateChoice: "yesterday", dateText: "" }, "2026-12-18")).toBe("2026-12-17");
    expect(dayOf({ dateChoice: "other", dateText: " 2026-01-05 " }, "2026-12-18")).toBe(
      "2026-01-05",
    );
  });

  describe("by the device's clock", () => {
    afterEach(() => jest.useRealTimers());

    it("accepts a date typed as local tomorrow, and refuses the day after", () => {
      // Late on the 31st locally: tomorrow is the 1st of the next year.
      jest.useFakeTimers({ now: new Date(2026, 11, 31, 23, 45) });
      const today = localToday();
      expect(today).toBe("2026-12-31");
      const typed = (dateText: string) =>
        checkExpenseForm(form({ dateChoice: "other", dateText }), context({ today }));
      expect(success(typed("2027-01-01")).body.expense_date).toBe("2027-01-01");
      expect(failure(typed("2027-01-02")).errors.date).toBe("Use a date no later than tomorrow.");
    });
  });

  it.each([
    ["2026-12-18", undefined],
    ["2026-12-19", undefined],
    ["2000-01-01", undefined],
    ["2024-02-29", undefined],
    ["2026-12-20", "Use a date no later than tomorrow."],
    ["1999-12-31", "Use a date from 1 Jan 2000 onwards."],
    ["2025-02-29", "That date doesn't exist."],
    ["2026-13-01", "That date doesn't exist."],
    ["2026-04-31", "That date doesn't exist."],
    ["2026-00-10", "That date doesn't exist."],
    ["18/12/2026", "Enter the date as YYYY-MM-DD, like 2026-12-18."],
    ["2026-1-5", "Enter the date as YYYY-MM-DD, like 2026-12-18."],
    ["", "Enter the date as YYYY-MM-DD, like 2026-12-18."],
  ])("checks %p", (text, message) => {
    expect(dateError(text, "2026-12-18")).toBe(message);
  });
});

describe("the expense form", () => {
  it("starts with me paying it all, split equally among everyone", () => {
    const start = newExpenseForm(people, "c1");
    expect(start.payerMode).toBe("me");
    expect(start.splitMethod).toBe("equal");
    expect(start.included).toEqual(people);
    expect(start.dateChoice).toBe("today");
    expect(start.categoryId).toBe("c1");
  });

  it("builds an equal split with me as the only payer", () => {
    const { body, reason } = success(
      checkExpenseForm(form({ title: "  Dinner  ", description: " Cake\r\ntoo " }), context()),
    );
    expect(body).toEqual({
      title: "Dinner",
      description: "Cake\ntoo",
      category_id: "c1",
      expense_date: "2026-12-18",
      amount: { amount: "1500.00", currency: "PKR" },
      payers: [{ user_id: "u1", amount: "1500.00" }],
      split: {
        method: "equal",
        participants: [{ user_id: "u1" }, { user_id: "u3" }, { user_id: "u9" }],
      },
    });
    expect(reason).toBeNull();
    expect(ledgerOf(body)).toEqual({
      amount: body.amount,
      payers: body.payers,
      split: body.split,
    });
  });

  it("sends an empty description as null, and the day picked", () => {
    const { body } = success(checkExpenseForm(form({ dateChoice: "yesterday" }), context()));
    expect(body.description).toBeNull();
    expect(body.expense_date).toBe("2026-12-17");
  });

  it("splits only among the people ticked, in the order shown", () => {
    const { body } = success(checkExpenseForm(form({ included: ["u9", "u1"] }), context()));
    expect(body.split.participants).toEqual([{ user_id: "u1" }, { user_id: "u9" }]);
  });

  it("keeps the ticked order for an edit, once each, among the people shown", () => {
    const { body } = success(
      checkExpenseForm(form({ included: ["u9", "u1", "u9", "u7"] }), context(), {
        keepOrder: true,
      }),
    );
    expect(body.split.participants).toEqual([{ user_id: "u9" }, { user_id: "u1" }]);
  });

  it("takes payers' amounts written with different decimals", () => {
    const { body } = success(
      checkExpenseForm(
        form({ amount: "1500.50", payerMode: "several", payerAmounts: { u1: "1000", u3: "500.5" } }),
        context(),
      ),
    );
    expect(body.payers).toEqual([
      { user_id: "u1", amount: "1000.00" },
      { user_id: "u3", amount: "500.50" },
    ]);
    const mixed = success(
      checkExpenseForm(
        form({
          amount: "1500.5",
          payerMode: "several",
          payerAmounts: { u1: "1000", u3: "500.50" },
        }),
        context(),
      ),
    );
    expect(mixed.body.amount.amount).toBe("1500.50");
    const off = failure(
      checkExpenseForm(
        form({ amount: "1500.50", payerMode: "several", payerAmounts: { u1: "1000", u3: "500.05" } }),
        context(),
      ),
    );
    expect(off.errors.payer).toBe("Payments add up to PKR 1,500.05, not PKR 1,500.50.");
  });

  it("has someone else pay the whole amount", () => {
    const { body } = success(
      checkExpenseForm(form({ payerMode: "other", otherPayer: "u3" }), context()),
    );
    expect(body.payers).toEqual([{ user_id: "u3", amount: "1500.00" }]);
    const unpicked = failure(checkExpenseForm(form({ payerMode: "other" }), context()));
    expect(unpicked.errors.payer).toBe("Pick who paid.");
  });

  it("takes several payers whose amounts add up to the total", () => {
    const { body } = success(
      checkExpenseForm(
        form({ payerMode: "several", payerAmounts: { u1: "1000", u3: "500.00", u9: " " } }),
        context(),
      ),
    );
    expect(body.payers).toEqual([
      { user_id: "u1", amount: "1000.00" },
      { user_id: "u3", amount: "500.00" },
    ]);
  });

  it("says by how much several payers miss the total", () => {
    const result = failure(
      checkExpenseForm(
        form({ payerMode: "several", payerAmounts: { u1: "1000", u3: "499.99" } }),
        context(),
      ),
    );
    expect(result.errors.payer).toBe("Payments add up to PKR 1,499.99, not PKR 1,500.00.");
    expect(result.first).toBe(result.errors.payer);
  });

  it("points at a payer's bad amount, and wants at least one payer", () => {
    const bad = failure(
      checkExpenseForm(form({ payerMode: "several", payerAmounts: { u3: "0" } }), context()),
    );
    expect(bad.errors.payerAmounts).toEqual({ u3: "Enter an amount above zero." });
    expect(bad.errors.payer).toBeUndefined();
    const none = failure(checkExpenseForm(form({ payerMode: "several" }), context()));
    expect(none.errors.payer).toBe("Enter what each person paid.");
  });

  it("allows 10 payers but not 11", () => {
    const many = Array.from({ length: 11 }, (_, i) => `p${i}`);
    const ctx = context({ people: many, active: new Set(many), me: "p0" });
    const amounts = (count: number) =>
      Object.fromEntries(many.slice(0, count).map((id) => [id, "100"]));
    success(
      checkExpenseForm(
        form({ amount: "1000", payerMode: "several", payerAmounts: amounts(10), included: many }),
        ctx,
      ),
    );
    const refused = failure(
      checkExpenseForm(
        form({ amount: "1100", payerMode: "several", payerAmounts: amounts(11), included: many }),
        ctx,
      ),
    );
    expect(refused.errors.payer).toBe("At most 10 people can pay for one expense.");
  });

  it("allows 50 people sharing but not 51", () => {
    const many = Array.from({ length: 51 }, (_, i) => `p${i}`);
    const ctx = context({ people: many, active: new Set(many), me: "p0" });
    success(checkExpenseForm(form({ included: many.slice(0, 50) }), ctx));
    const refused = failure(checkExpenseForm(form({ included: many }), ctx));
    expect(refused.errors.split).toBe("At most 50 people can share one expense.");
  });

  it("wants someone to share it", () => {
    const result = failure(checkExpenseForm(form({ included: [] }), context()));
    expect(result.errors.split).toBe("Pick at least one person to share it.");
  });

  it("splits by exact amounts that add up to the total", () => {
    const exact = { u1: "500", u3: "999.99", u9: "0.01" };
    const { body } = success(
      checkExpenseForm(
        form({ splitMethod: "exact", inputs: { exact, percentage: {}, shares: {} } }),
        context(),
      ),
    );
    expect(body.split).toEqual({
      method: "exact",
      participants: [
        { user_id: "u1", amount: "500.00" },
        { user_id: "u3", amount: "999.99" },
        { user_id: "u9", amount: "0.01" },
      ],
    });
    const off = failure(
      checkExpenseForm(
        form({
          splitMethod: "exact",
          inputs: { exact: { ...exact, u9: "0.02" }, percentage: {}, shares: {} },
        }),
        context(),
      ),
    );
    expect(off.errors.split).toBe("Amounts add up to PKR 1,500.01, not PKR 1,500.00.");
  });

  it("asks for each ticked person's input", () => {
    const result = failure(
      checkExpenseForm(
        form({
          splitMethod: "exact",
          inputs: { exact: { u1: "1500" }, percentage: {}, shares: {} },
        }),
        context(),
      ),
    );
    expect(result.errors.splitPeople).toEqual({ u3: "Enter an amount.", u9: "Enter an amount." });
    // No total is claimed until every amount can be read.
    expect(result.errors.split).toBeUndefined();
  });

  it("splits by percentages adding up to exactly 100, with 4 decimals", () => {
    const percentage = { u1: "33.3334", u3: "33.3333", u9: "33.3333%" };
    const { body } = success(
      checkExpenseForm(
        form({ splitMethod: "percentage", inputs: { exact: {}, percentage, shares: {} } }),
        context(),
      ),
    );
    expect(body.split).toEqual({
      method: "percentage",
      participants: [
        { user_id: "u1", percent: "33.3334" },
        { user_id: "u3", percent: "33.3333" },
        { user_id: "u9", percent: "33.3333" },
      ],
    });
    const short = failure(
      checkExpenseForm(
        form({
          splitMethod: "percentage",
          inputs: { exact: {}, percentage: { ...percentage, u1: "33.3333" }, shares: {} },
        }),
        context(),
      ),
    );
    expect(short.errors.split).toBe("Percentages add up to 99.9999%, not 100%.");
  });

  it("accepts 33.3333 + 33.3333 + 33.3334 but not 33.3333 three times", () => {
    const percentage = { u1: "33.3333", u3: "33.3333", u9: "33.3334" };
    const { body } = success(
      checkExpenseForm(
        form({ splitMethod: "percentage", inputs: { exact: {}, percentage, shares: {} } }),
        context(),
      ),
    );
    expect(body.split.participants).toEqual([
      { user_id: "u1", percent: "33.3333" },
      { user_id: "u3", percent: "33.3333" },
      { user_id: "u9", percent: "33.3334" },
    ]);
    const thirds = failure(
      checkExpenseForm(
        form({
          splitMethod: "percentage",
          inputs: { exact: {}, percentage: { ...percentage, u9: "33.3333" }, shares: {} },
        }),
        context(),
      ),
    );
    expect(thirds.errors.split).toBe("Percentages add up to 99.9999%, not 100%.");
  });

  it("splits by shares, sent in their shortest form", () => {
    const { body } = success(
      checkExpenseForm(
        form({
          splitMethod: "shares",
          inputs: { exact: {}, percentage: {}, shares: { u1: "2.50", u3: "1", u9: "001" } },
        }),
        context(),
      ),
    );
    expect(body.split.participants).toEqual([
      { user_id: "u1", shares: "2.5" },
      { user_id: "u3", shares: "1" },
      { user_id: "u9", shares: "1" },
    ]);
  });

  it("keeps each method's inputs and sends only the chosen method's", () => {
    const { body } = success(
      checkExpenseForm(
        form({
          splitMethod: "equal",
          inputs: { exact: { u1: "9" }, percentage: { u1: "10" }, shares: { u1: "3" } },
        }),
        context(),
      ),
    );
    expect(body.split.participants[0]).toEqual({ user_id: "u1" });
  });

  it("works in JPY without decimals", () => {
    const ctx = context({ currency: "JPY" });
    const { body } = success(
      checkExpenseForm(
        form({
          amount: "3000",
          splitMethod: "exact",
          inputs: { exact: { u1: "1000", u3: "1000", u9: "1000" }, percentage: {}, shares: {} },
        }),
        ctx,
      ),
    );
    expect(body.amount).toEqual({ amount: "3000", currency: "JPY" });
    expect(body.payers).toEqual([{ user_id: "u1", amount: "3000" }]);
    const refused = failure(checkExpenseForm(form({ amount: "30.5" }), ctx));
    expect(refused.errors.amount).toBe("JPY amounts have no decimals.");
  });

  it("checks the title, notes, category, date and amount", () => {
    const result = failure(
      checkExpenseForm(
        form({
          title: "line\nbreak",
          description: "x".repeat(1001),
          categoryId: "",
          dateChoice: "other",
          dateText: "2026-12-25",
          amount: "",
        }),
        context(),
      ),
    );
    expect(result.errors).toMatchObject({
      title: "Use one line, without hidden characters.",
      description: "Use at most 1000 characters.",
      category: "Pick a category.",
      date: "Use a date no later than tomorrow.",
      amount: "Enter an amount.",
    });
    expect(result.first).toBe("Use one line, without hidden characters.");
  });

  it("applies the expense text rule, allowing joiners but not bidi controls", () => {
    // U+200C (Urdu's zero-width non-joiner) is allowed in an expense title.
    success(checkExpenseForm(form({ title: "می\u200Cروم" }), context()));
    const bidi = failure(checkExpenseForm(form({ title: "abc\u202Edef" }), context()));
    expect(bidi.errors.title).toBe("Use one line, without hidden characters.");
    expect(failure(checkExpenseForm(form({ title: "  " }), context())).errors.title).toBe(
      "Enter a title.",
    );
    // 120 characters fit, counted as characters, not UTF-16 units.
    success(checkExpenseForm(form({ title: "😀".repeat(120) }), context()));
    expect(
      failure(checkExpenseForm(form({ title: "a".repeat(121) }), context())).errors.title,
    ).toBe("Use at most 120 characters.");
    const notes = failure(checkExpenseForm(form({ description: "tab\there" }), context()));
    expect(notes.errors.description).toBe("Remove hidden or control characters.");
  });

  it("takes an optional reason for an edit", () => {
    expect(
      success(checkExpenseForm(form({ reason: "  " }), context(), { withReason: true })).reason,
    ).toBeNull();
    expect(
      success(
        checkExpenseForm(form({ reason: " Wrong\r\namount " }), context(), { withReason: true }),
      ).reason,
    ).toBe("Wrong\namount");
    expect(
      failure(checkExpenseForm(form({ reason: "r".repeat(501) }), context(), { withReason: true }))
        .errors.reason,
    ).toBe("Use at most 500 characters.");
  });

  it("refuses anyone who is no longer in the group", () => {
    const ctx = context({ active: new Set(["u1", "u3"]) });
    const shared = failure(checkExpenseForm(form(), ctx));
    expect(shared.errors.splitPeople).toEqual({
      u9: "No longer in the group, so they can't be on this expense: tap them to take them off.",
    });
    const paid = failure(
      checkExpenseForm(form({ payerMode: "other", otherPayer: "u9", included: ["u1"] }), ctx),
    );
    expect(paid.errors.payer).toBe("No longer in the group, so they can't be on this expense.");
    const several = failure(
      checkExpenseForm(
        form({ payerMode: "several", payerAmounts: { u9: "1500" }, included: ["u1"] }),
        ctx,
      ),
    );
    expect(several.errors.payerAmounts.u9).toBe(
      "No longer in the group, so they can't be on this expense.",
    );
  });

  it("never reads an inherited property as an input", () => {
    expect(own({}, "constructor")).toBe("");
    expect(own({ a: "1" }, "a")).toBe("1");
  });
});

describe("filling the form from an expense", () => {
  const base: Expense = {
    id: "e1",
    group_id: "g1",
    status: "active",
    title: "Dinner",
    amount: { amount: "1500.00", currency: "PKR" },
    category: { id: "c2", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 2,
    version: 2,
    created_by: { id: "u1", display_name: "Ayesha" },
    my_share: "500.00",
    my_net: "1000.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T10:00:00Z",
    description: null,
    payers: [{ user_id: "u1", amount: "1500.00" }],
    splits: [
      { user_id: "u1", share: "750.00" },
      { user_id: "u3", share: "750.00" },
    ],
    debts: [],
    has_completed_settlements: false,
    attachments: [],
  };

  it("fills an equal split I paid, dated yesterday", () => {
    const filled = formFromExpense(base, "u1", "2026-12-18");
    expect(filled).toMatchObject({
      title: "Dinner",
      description: "",
      categoryId: "c2",
      dateChoice: "yesterday",
      amount: "1500.00",
      payerMode: "me",
      splitMethod: "equal",
      included: ["u1", "u3"],
      reason: "",
    });
    // Unchanged, it makes the same expense again.
    const { body } = success(checkExpenseForm(filled, context()));
    expect(body.split.participants).toEqual([{ user_id: "u1" }, { user_id: "u3" }]);
    expect(body.expense_date).toBe("2026-12-17");
  });

  it("fills someone else paying, and an older day as text", () => {
    const filled = formFromExpense(
      { ...base, expense_date: "2026-11-02", payers: [{ user_id: "u3", amount: "1500.00" }] },
      "u1",
      "2026-12-18",
    );
    expect(filled).toMatchObject({
      payerMode: "other",
      otherPayer: "u3",
      dateChoice: "other",
      dateText: "2026-11-02",
    });
  });

  it("keeps the saved split's order, so an unchanged edit sends the same split", () => {
    const saved: Expense = {
      ...base,
      split_method: "exact",
      splits: [
        { user_id: "u9", share: "300.00", amount: "300.00" },
        { user_id: "u3", share: "700.00", amount: "700.00" },
        { user_id: "u1", share: "500.00", amount: "500.00" },
      ],
    };
    const filled = formFromExpense(saved, "u1", "2026-12-18");
    expect(filled.included).toEqual(["u9", "u3", "u1"]);
    const { body } = success(checkExpenseForm(filled, context(), { keepOrder: true }));
    expect(body.split).toEqual({
      method: "exact",
      participants: [
        { user_id: "u9", amount: "300.00" },
        { user_id: "u3", amount: "700.00" },
        { user_id: "u1", amount: "500.00" },
      ],
    });

    // u9 has left: unticked, the others keep their order.
    const left = context({ people: ["u1", "u3", "u9"], active: new Set(["u1", "u3"]) });
    const unticked = { ...filled, included: ["u3", "u1"], amount: "1200.00" };
    expect(
      success(checkExpenseForm(unticked, left, { keepOrder: true })).body.split.participants,
    ).toEqual([
      { user_id: "u3", amount: "700.00" },
      { user_id: "u1", amount: "500.00" },
    ]);

    // Someone newly ticked comes after the saved order.
    const equal = formFromExpense(
      { ...base, splits: [{ user_id: "u3", share: "1500.00" }] },
      "u1",
      "2026-12-18",
    );
    const ticked = { ...equal, included: [...equal.included, "u1"] };
    expect(
      success(checkExpenseForm(ticked, context(), { keepOrder: true })).body.split.participants,
    ).toEqual([{ user_id: "u3" }, { user_id: "u1" }]);
  });

  it("fills several payers and each method's inputs", () => {
    const several = formFromExpense(
      {
        ...base,
        payers: [
          { user_id: "u1", amount: "1000.00" },
          { user_id: "u3", amount: "500.00" },
        ],
        split_method: "percentage",
        splits: [
          { user_id: "u1", share: "750.00", percent: "50.0000" },
          { user_id: "u3", share: "750.00", percent: "50" },
        ],
      },
      "u1",
      "2026-12-18",
    );
    expect(several.payerMode).toBe("several");
    expect(several.payerAmounts).toEqual({ u1: "1000.00", u3: "500.00" });
    expect(several.inputs.percentage).toEqual({ u1: "50", u3: "50" });
    success(checkExpenseForm(several, context()));

    const exact = formFromExpense(
      {
        ...base,
        split_method: "exact",
        splits: [
          { user_id: "u1", share: "1000.00", amount: "1000.00" },
          { user_id: "u3", share: "500.00", amount: "500.00" },
        ],
      },
      "u1",
      "2026-12-18",
    );
    expect(exact.inputs.exact).toEqual({ u1: "1000.00", u3: "500.00" });

    const shares = formFromExpense(
      {
        ...base,
        split_method: "shares",
        splits: [
          { user_id: "u1", share: "1000.00", shares: "2.0000" },
          { user_id: "u3", share: "500.00", shares: "1" },
        ],
      },
      "u1",
      "2026-12-18",
    );
    expect(shares.inputs.shares).toEqual({ u1: "2", u3: "1" });
  });
});

describe("scheduling", () => {
  const scheduled = (extra: Partial<ExpenseForm>) =>
    checkExpenseForm(form({ repeat: "monthly", startText: "2026-12-18", ...extra }), context());

  it.each([
    [{ startText: "" }, "Enter the date as YYYY-MM-DD, like 2026-12-18."],
    [{ startText: "2027-02-29" }, "That date doesn't exist."],
    [{ startText: "2026-12-17" }, "Use today or a later date."],
    [{ startText: "2027-12-20" }, "Use a date within the next year."],
    [{ intervalText: "0" }, "Enter a whole number from 1 to 12."],
    [{ intervalText: "13" }, "Enter a whole number from 1 to 12."],
    [{ intervalText: "1.5" }, "Enter a whole number from 1 to 12."],
    [{ endText: "2026-12-17" }, "Use a date on or after the first date."],
    [{ endText: "2101-01-01" }, "Use a date no later than 31 Dec 2100."],
    [{ endText: "soon" }, "Enter the date as YYYY-MM-DD, like 2026-12-18."],
  ])("refuses %p", (extra, message) => {
    expect(failure(scheduled(extra)).first).toBe(message);
  });

  it("allows a start 366 days ahead and an end on the first date", () => {
    expect(success(scheduled({ startText: "2027-12-19" })).schedule?.start_date).toBe("2027-12-19");
    expect(success(scheduled({ endText: "2026-12-18" })).schedule?.end_date).toBe("2026-12-18");
  });

  it("sends once with interval 1 and no end, and a template without the date", () => {
    const result = success(scheduled({ repeat: "once", intervalText: "9", endText: "junk" }));
    const input = recurringInputOf(result.body, result.schedule!);
    expect(input).toMatchObject({
      rule: "once",
      interval: 1,
      start_date: "2026-12-18",
      end_date: null,
    });
    expect(input.template).not.toHaveProperty("expense_date");
  });

  it("has no schedule when it doesn't repeat", () => {
    expect(success(checkExpenseForm(form(), context()))).not.toHaveProperty("schedule");
  });
});
