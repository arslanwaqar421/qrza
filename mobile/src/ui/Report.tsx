/** What the personal and group report screens share: the period picker and the rows. */

import { type ReactNode, useState } from "react";
import { Text, View } from "react-native";

import type { ReportPeriod } from "../api/reports";
import { formatDay } from "../data/dates";
import { direction, formatAmount, magnitude } from "../data/money";
import {
  checkCustomPeriod,
  type PeriodChoice,
  PERIOD_OPTIONS,
  presetPeriod,
} from "../data/reportPeriod";
import { Button } from "./Button";
import { Choice } from "./Choice";
import { TextField } from "./TextField";
import { makeStyles, radius, space } from "./theme";

/**
 * The period picker with the report under it. The report is keyed by the
 * period, so a new period starts from nothing and never shows old figures.
 */
export function ReportByPeriod({ report }: { report: (period: ReportPeriod) => ReactNode }) {
  const styles = useStyles();
  const [choice, setChoice] = useState<PeriodChoice>("year");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [errors, setErrors] = useState<{ from?: string; to?: string }>({});
  const [applied, setApplied] = useState<ReportPeriod | null>(null);
  const period = choice === "custom" ? applied : presetPeriod(choice);

  function apply() {
    const checked = checkCustomPeriod(from, to);
    if (!checked.ok) {
      setErrors({ from: checked.fromError, to: checked.toError });
      return;
    }
    setErrors({});
    setApplied(checked.period);
  }

  return (
    <>
      <Choice label="Period" options={PERIOD_OPTIONS} value={choice} onChange={setChoice} />
      {choice === "custom" ? (
        <View style={styles.custom}>
          <TextField
            label="From (YYYY-MM-DD)"
            value={from}
            onChangeText={setFrom}
            error={errors.from}
            keyboardType="numbers-and-punctuation"
            autoCorrect={false}
            maxLength={10}
          />
          <TextField
            label="To (YYYY-MM-DD)"
            value={to}
            onChangeText={setTo}
            error={errors.to}
            keyboardType="numbers-and-punctuation"
            autoCorrect={false}
            maxLength={10}
          />
          <Button title="Apply" variant="secondary" onPress={apply} />
        </View>
      ) : null}
      {period ? (
        <View key={`${period.from ?? ""}_${period.to ?? ""}`} style={styles.report}>
          {report(period)}
        </View>
      ) : (
        <Text style={styles.muted}>Enter both dates, then apply them.</Text>
      )}
    </>
  );
}

/** The days the answer covers, as the server said them. */
export function PeriodLine({ from, to }: { from: string; to: string }) {
  const styles = useStyles();
  return <Text style={styles.muted}>{`${formatDay(from)} to ${formatDay(to)}`}</Text>;
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  const styles = useStyles();
  return (
    <View style={styles.list}>
      <Text style={styles.heading} accessibilityRole="header">
        {title}
      </Text>
      {children}
    </View>
  );
}

/** One figure or breakdown line, wrapping in full and read aloud as one sentence. */
export function ReportRow({
  title,
  lines,
  label,
}: {
  title: string;
  lines: string[];
  label: string;
}) {
  const styles = useStyles();
  return (
    <View style={styles.row} accessible accessibilityLabel={label}>
      <Text style={styles.title}>{title}</Text>
      {lines.map((line, index) => (
        <Text key={index} style={styles.line}>
          {line}
        </Text>
      ))}
    </View>
  );
}

/** A quiet line between a report's sections. */
export function ReportNote({ children }: { children: ReactNode }) {
  return <Text style={useStyles().muted}>{children}</Text>;
}

/**
 * A period's net against the share. Payments are not part of it, so it is never
 * worded as money owed.
 */
export function shareText(net: string, currency: string, whose: "your" | "their"): string {
  const way = direction(net);
  if (way === "unknown") return "Difference unavailable";
  if (way === "settled") return `Paid exactly ${whose} share`;
  const amount = formatAmount(magnitude(net), currency);
  return `Paid ${amount} ${way === "owed" ? "more" : "less"} than ${whose} share`;
}

const useStyles = makeStyles((colors) => ({
  custom: { gap: space.xs },
  report: { gap: space.md },
  list: { gap: space.xs },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  row: {
    gap: 2,
    paddingVertical: 12,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  line: { fontSize: 14, color: colors.muted },
}));
