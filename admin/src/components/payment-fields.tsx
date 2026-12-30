"use client";

import { amountPattern } from "@/lib/client/currencies";
import { SETTLEMENT_METHOD_LABEL } from "@/lib/client/labels";
import type { SettlementMethod } from "@/lib/client/types";

const METHODS = Object.keys(SETTLEMENT_METHOD_LABEL) as SettlementMethod[];

/** How much, how it was paid and an optional note: the same for every payment. */
export function PaymentFields({
  currency,
  amount,
  onAmount,
  method,
  onMethod,
  note,
  onNote,
}: {
  currency: string;
  amount: string;
  onAmount: (amount: string) => void;
  method: string;
  onMethod: (method: string) => void;
  note: string;
  onNote: (note: string) => void;
}) {
  return (
    <>
      <label>
        Amount ({currency})
        <input
          name="amount"
          value={amount}
          onChange={(event) => onAmount(event.target.value)}
          required
          inputMode="decimal"
          pattern={amountPattern(currency)}
        />
      </label>
      <label>
        How it was paid
        <select name="method" value={method} onChange={(event) => onMethod(event.target.value)} required>
          <option value="" disabled>
            Choose how it was paid
          </option>
          {METHODS.map((m) => (
            <option key={m} value={m}>
              {SETTLEMENT_METHOD_LABEL[m]}
            </option>
          ))}
        </select>
      </label>
      <label>
        Note (optional)
        <textarea name="note" value={note} onChange={(event) => onNote(event.target.value)} maxLength={500} rows={2} />
      </label>
    </>
  );
}
