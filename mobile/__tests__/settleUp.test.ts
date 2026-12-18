import type { DebtView } from "../src/api/debts";
import { KEY_LENGTH, newIdempotencyKey } from "../src/data/idempotency";
import {
  checkPayment,
  minorUnits,
  netsFromDebts,
  netWithText,
  newPaymentForm,
  type PaymentForm,
  payableUnits,
  rejectNoteError,
  whyCantPay,
} from "../src/data/settleUp";

const KEY = /^[A-Za-z0-9_-]{32,128}$/;

describe("idempotency keys", () => {
  it("uses the secure random source when there is one", () => {
    const getRandomValues = jest.fn((array: Uint8Array) => {
      array.forEach((_, index) => {
        array[index] = index * 7;
      });
      return array;
    });
    const key = newIdempotencyKey({ getRandomValues });
    expect(getRandomValues).toHaveBeenCalledTimes(1);
    expect(key).toHaveLength(KEY_LENGTH);
    expect(key).toMatch(KEY);
  });

  it("uses the platform's crypto by default", () => {
    const keys = new Set(Array.from({ length: 500 }, () => newIdempotencyKey()));
    expect(keys.size).toBe(500);
    for (const key of keys) expect(key).toMatch(KEY);
  });

  it("falls back to time, a counter and Math.random without one", () => {
    const now = jest.spyOn(Date, "now").mockReturnValue(1_766_000_000_000);
    const random = jest.spyOn(Math, "random").mockReturnValue(0.5);
    try {
      // Same time, same "random" numbers: the counter still tells them apart.
      const keys = Array.from({ length: 100 }, () => newIdempotencyKey(null));
      expect(new Set(keys).size).toBe(100);
      for (const key of keys) expect(key).toMatch(KEY);
      expect(newIdempotencyKey({})).toMatch(KEY);
    } finally {
      now.mockRestore();
      random.mockRestore();
    }
  });
});

describe("amounts from the API", () => {
  it("reads decimal text as minor units", () => {
    expect(minorUnits("1500.50", "PKR")).toBe(BigInt(150050));
    expect(minorUnits("1500", "PKR")).toBe(BigInt(150000));
    expect(minorUnits("0.5", "PKR")).toBe(BigInt(50));
    expect(minorUnits("1500.00", "JPY")).toBe(BigInt(1500));
  });

  it("refuses what isn't a plain amount in the currency", () => {
    expect(minorUnits("-5.00", "PKR")).toBeNull();
    expect(minorUnits("1.005", "PKR")).toBeNull();
    expect(minorUnits("1500.50", "JPY")).toBeNull();
    expect(minorUnits("1e3", "PKR")).toBeNull();
  });

  it("leaves pending payments out of what can still be paid", () => {
    const debt = {
      outstanding: { amount: "1000.00", currency: "PKR" },
      settlements: [
        { id: "s1", amount: "300.00", method: "cash", status: "pending", created_at: "" },
        { id: "s2", amount: "200.00", method: "cash", status: "rejected", created_at: "" },
      ],
    };
    expect(payableUnits(debt)).toBe(BigInt(70000));
    expect(
      payableUnits({
        ...debt,
        settlements: [{ ...debt.settlements[0], amount: "1000.00" }],
      }),
    ).toBe(BigInt(0));
    expect(payableUnits({ ...debt, outstanding: { amount: "x", currency: "PKR" } })).toBeNull();
  });
});

describe("the payment form", () => {
  const payable = BigInt(50000); // PKR 500.00
  const form = (patch: Partial<PaymentForm> = {}): PaymentForm => ({
    amount: "500.00",
    method: "cash",
    note: "",
    ...patch,
  });

  it("starts with what is left to pay and no method", () => {
    expect(newPaymentForm(payable, "PKR")).toEqual({ amount: "500.00", method: "", note: "" });
    expect(newPaymentForm(BigInt(1500), "JPY").amount).toBe("1500");
    expect(newPaymentForm(BigInt(0), "PKR").amount).toBe("");
  });

  it("builds the request body, note cleaned or null", () => {
    expect(checkPayment(form({ amount: "200.5", note: " Sent\r\nthanks " }), "d1", "PKR", payable))
      .toEqual({
        ok: true,
        body: {
          debt_id: "d1",
          amount: { amount: "200.50", currency: "PKR" },
          method: "cash",
          note: "Sent\nthanks",
        },
      });
    const plain = checkPayment(form(), "d1", "PKR", payable);
    expect(plain.ok && plain.body.note).toBeNull();
  });

  it("reads Urdu and Arabic digits and decimal marks", () => {
    const urdu = checkPayment(form({ amount: "۲۵۰٫۵۰" }), "d1", "PKR", payable);
    expect(urdu.ok && urdu.body.amount.amount).toBe("250.50");
    const arabic = checkPayment(form({ amount: "١٢٣,٤" }), "d1", "PKR", payable);
    expect(arabic.ok && arabic.body.amount.amount).toBe("123.40");
  });

  it.each([
    ["", "Enter an amount."],
    ["0", "Enter an amount above zero."],
    ["0.00", "Enter an amount above zero."],
    ["-5", "Enter an amount like 1500.50."],
    ["10.555", "Use at most 2 decimal places."],
    ["1,000", "Write the amount without commas or spaces."],
    ["500.01", "That's more than the PKR 500.00 left to pay."],
  ])("refuses the amount %p", (amount, message) => {
    const checked = checkPayment(form({ amount }), "d1", "PKR", payable);
    expect(checked.ok).toBe(false);
    expect(!checked.ok && checked.errors.amount).toBe(message);
  });

  it("allows exactly what is left, and keeps to the currency's decimals", () => {
    expect(checkPayment(form({ amount: "500" }), "d1", "PKR", payable).ok).toBe(true);
    const yen = checkPayment(form({ amount: "10.5" }), "d1", "JPY", BigInt(100));
    expect(!yen.ok && yen.errors.amount).toBe("JPY amounts have no decimals.");
  });

  it("asks for a method and a valid note", () => {
    const checked = checkPayment(
      form({ method: "", note: `bad\u202Etext` }),
      "d1",
      "PKR",
      payable,
    );
    expect(checked.ok).toBe(false);
    if (checked.ok) return;
    expect(checked.errors.method).toBe("Pick how it was paid.");
    expect(checked.errors.note).toBe("Remove hidden or control characters.");
    expect(checked.first).toBe("Pick how it was paid.");
    const long = checkPayment(form({ note: "a".repeat(501) }), "d1", "PKR", payable);
    expect(!long.ok && long.errors.note).toBe("Use at most 500 characters.");
  });

  it("allows line breaks and Urdu joiners in notes, like the API", () => {
    expect(rejectNoteError("پیسے\u200Cنہیں\nملے")).toBeUndefined();
    expect(rejectNoteError("tab\there")).toBe("Remove hidden or control characters.");
    expect(rejectNoteError("")).toBeUndefined();
  });
});

const person = (id: string, name: string | null) => ({ id, display_name: name });

function debt(id: string, debtor: string, creditor: string, outstanding: string): DebtView {
  return {
    id,
    group_id: "g1",
    expense_id: "e1",
    expense_title: "Dinner",
    debtor: person(debtor, debtor.toUpperCase()),
    creditor: person(creditor, creditor.toUpperCase()),
    original: { amount: outstanding, currency: "PKR" },
    current: { amount: outstanding, currency: "PKR" },
    outstanding: { amount: outstanding, currency: "PKR" },
    status: "open",
    created_at: "2026-12-18T00:00:00Z",
    settled_at: null,
  };
}

describe("nets with people", () => {
  it("adds up debts per person, positive when they owe me", () => {
    const nets = netsFromDebts(
      [
        debt("d1", "u2", "u1", "500.00"),
        debt("d2", "u1", "u2", "200.50"),
        debt("d3", "u1", "u3", "100.00"),
        debt("d4", "u4", "u1", "50.00"),
        debt("d5", "u1", "u4", "50.00"),
        debt("d6", "u5", "u6", "10.00"),
      ],
      "u1",
    );
    expect(nets).toEqual([
      { person: person("u2", "U2"), net: "299.50" },
      { person: person("u3", "U3"), net: "-100.00" },
    ]);
  });

  it("words a net from my side", () => {
    expect(netWithText("299.50", "PKR")).toBe("Owes you PKR 299.50");
    expect(netWithText("-1200.00", "PKR")).toBe("You owe PKR 1,200.00");
    expect(netWithText("0.00", "PKR")).toBe("Settled up");
    expect(netWithText("x", "PKR")).toBe("Balance unavailable");
  });
});

describe("who can record a payment", () => {
  const active = { status: "active", role: "member" };
  const open = debt("d1", "u1", "u2", "500.00");

  it("lets either person on an open debt record one", () => {
    expect(whyCantPay(active, open, "u1", BigInt(1))).toBeNull();
    expect(whyCantPay(active, open, "u2", BigInt(1))).toBeNull();
    expect(whyCantPay(active, open, "u1", BigInt(1), { status: "active" })).toBeNull();
  });

  it("explains each refusal", () => {
    expect(whyCantPay(active, open, "u3", BigInt(1))).toBe(
      "Only the two people on a debt can record a payment against it.",
    );
    expect(whyCantPay(active, open, null, BigInt(1))).toBe(
      "Only the two people on a debt can record a payment against it.",
    );
    expect(whyCantPay({ ...active, status: "archived" }, open, "u1", BigInt(1))).toBe(
      "This workspace is archived, so payments can't be recorded.",
    );
    expect(whyCantPay({ ...active, role: "viewer" }, open, "u1", BigInt(1))).toBe(
      "Viewers can see debts but can't record payments.",
    );
    expect(whyCantPay(active, { ...open, status: "settled" }, "u1", BigInt(1))).toBe(
      "This debt is already settled or closed.",
    );
    expect(whyCantPay(active, open, "u1", BigInt(0))).toBe(
      "Payments waiting to be confirmed already cover what is owed. They need an answer first.",
    );
    expect(whyCantPay(active, open, "u1", BigInt(1), { status: "archived" })).toBe(
      "This group is archived, so payments can't be recorded.",
    );
    expect(whyCantPay(active, open, "u1", null)).toBe(
      "This debt can't be read right now. Try again later.",
    );
  });
});
