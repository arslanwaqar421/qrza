import { Text, View } from "react-native";

import type { Total } from "../api/home";
import { isOpen, leadTotal, otherTotalText, overallText } from "../data/home";
import { direction, formatShort, magnitude } from "../data/money";
import { minorUnits } from "../data/settleUp";
import { BigAmount } from "./BigAmount";
import { makeStyles, space } from "./theme";

/** Where the person stands over all their groups, each currency on its own. */
export function Totals({ totals }: { totals: Total[] }) {
  const styles = useStyles();
  const { lead, others } = leadTotal(totals);
  if (!lead) return null;
  return (
    <View style={styles.box}>
      <View>
        <Text style={styles.overall}>{overallText(lead.net)}</Text>
        {direction(lead.net) === "unknown" ? null : (
          <BigAmount amount={magnitude(lead.net)} currency={lead.currency} />
        )}
      </View>
      {isOpen(lead) ? <OwedAndOwe total={lead} /> : null}
      {others.map((total) => (
        <Text key={total.currency} style={styles.other}>
          {otherTotalText(total)}
        </Text>
      ))}
    </View>
  );
}

function OwedAndOwe({ total: { currency, owed_to_me: owed, i_owe: owe } }: { total: Total }) {
  const styles = useStyles();
  const share = (amount: string) => Number(minorUnits(amount, currency) ?? 0);
  const sides = [
    { word: "Owed to you", amount: owed, fill: styles.owedFill, ink: styles.owed },
    { word: "You owe", amount: owe, fill: styles.oweFill, ink: styles.owe },
  ];
  return (
    <View style={styles.split}>
      {/* The figures under it say the same in words. */}
      <View
        style={styles.bar}
        accessibilityElementsHidden
        importantForAccessibility="no-hide-descendants"
        aria-hidden
      >
        {sides
          .filter((side) => share(side.amount) > 0)
          .map((side) => (
            <View key={side.word} style={[side.fill, { flex: share(side.amount) }, styles.part]} />
          ))}
      </View>
      <View style={styles.figures}>
        {sides.map((side, index) => {
          const text = formatShort(side.amount, currency);
          return (
            <View
              key={side.word}
              style={index ? styles.end : styles.start}
              accessible
              accessibilityLabel={`${side.word} ${text}`}
            >
              <Text style={styles.word}>{side.word}</Text>
              <Text style={side.ink}>{text}</Text>
            </View>
          );
        })}
      </View>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: space.lg },
  overall: { fontSize: 17, fontWeight: "500", color: colors.muted },
  split: { gap: 10 },
  bar: { height: 26, flexDirection: "row", gap: 4, borderRadius: 13, overflow: "hidden" },
  part: { minWidth: 10, borderRadius: 5 },
  owedFill: { backgroundColor: colors.owed },
  oweFill: { backgroundColor: colors.owe },
  figures: { flexDirection: "row", justifyContent: "space-between", gap: 12 },
  start: { flexShrink: 1 },
  end: { flexShrink: 1, alignItems: "flex-end" },
  word: { fontSize: 14, color: colors.muted },
  owed: { fontSize: 17, fontWeight: "700", color: colors.owed },
  owe: { fontSize: 17, fontWeight: "700", color: colors.owe },
  other: { fontSize: 15, fontWeight: "600", color: colors.text },
}));
