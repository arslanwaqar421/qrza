import type { CSSProperties } from "react";

import { tidyAmount } from "@/lib/client/money";
import { monthLabel, type MonthAmount } from "@/lib/client/reports";

const COMPACT = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

/** Amounts as parts of the largest, for the length of the bars. The words beside them are exact. */
function parts(amounts: string[]): number[] {
  const values = amounts.map((amount) => Math.max(0, Number(amount) || 0));
  const largest = Math.max(...values, 0);
  return values.map((value) => (largest === 0 ? 0 : value / largest));
}

function bar(part: number): CSSProperties {
  return { "--part": part.toFixed(4) } as CSSProperties;
}

/** One bar a month; the last one stands out. */
export function MonthBars({ label, currency, rows }: { label: string; currency: string; rows: MonthAmount[] }) {
  const heights = parts(rows.map((row) => row.amount));
  return (
    <ul className="bars" aria-label={label}>
      {rows.map((row, index) => {
        const exact = `${monthLabel(row.month)}: ${currency} ${tidyAmount(row.amount)}`;
        return (
          <li key={row.month} className={index === rows.length - 1 ? "now" : undefined} title={exact}>
            <span className="sr-only">{exact}</span>
            <span aria-hidden="true">{COMPACT.format(Number(row.amount) || 0)}</span>
            <span aria-hidden="true" className="bar" style={bar(heights[index])} />
            <span aria-hidden="true">{monthLabel(row.month).slice(0, 3)}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** One bar a category, the largest first. */
export function CategoryBars({
  label,
  currency,
  rows,
}: {
  label: string;
  currency: string;
  rows: { key: string; name: string; amount: string }[];
}) {
  const sorted = [...rows].sort((a, b) => Number(b.amount) - Number(a.amount));
  const widths = parts(sorted.map((row) => row.amount));
  return (
    <ul className="shares" aria-label={label}>
      {sorted.map((row, index) => (
        <li key={row.key}>
          <span>{row.name}</span>
          <span aria-hidden="true">
            <span className="bar" style={{ ...bar(widths[index]), display: "block" }} />
          </span>
          <span className="amount">
            {currency} {tidyAmount(row.amount)}
          </span>
        </li>
      ))}
    </ul>
  );
}
