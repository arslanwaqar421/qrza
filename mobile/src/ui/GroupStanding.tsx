import { Pressable, Text, View } from "react-native";

import type { PersonNet } from "../api/debts";
import { direction, formatShort, magnitude } from "../data/money";
import { shortNames } from "../data/names";
import { minorUnits } from "../data/settleUp";
import { BigAmount } from "./BigAmount";
import { Button } from "./Button";
import { makeStyles, useColors } from "./theme";

/** How many people have their own part of the bar; the rest are counted. */
const SHOWN = 3;

type Props = {
  /** The signed-in person's net in the whole group: signed decimal text. */
  net: string;
  currency: string;
  /** Who they owe or are owed by, the largest first. */
  people: PersonNet[];
  tones: Map<string, number>;
  picked: PersonNet | null;
  /** Whether the button names a payment to the one picked, or only leads to their debts. */
  mayPay: boolean;
  onPick: (userId: string | null) => void;
  /** Settle up with everyone, or with the one picked. */
  onSettle: () => void;
  onMore: () => void;
};

const nameOf = (item: PersonNet) => item.person.display_name ?? "Former participant";

/** People by how much is between them and the signed-in person, the largest first. */
export function largestFirst(people: PersonNet[], currency: string): PersonNet[] {
  const size = (item: PersonNet) => minorUnits(magnitude(item.net), currency) ?? BigInt(0);
  return [...people].sort((a, b) => {
    const [left, right] = [size(a), size(b)];
    return left === right ? nameOf(a).localeCompare(nameOf(b)) : left > right ? -1 : 1;
  });
}

function standingLine(net: string, picked: PersonNet | null): string {
  const way = direction(net);
  if (way === "unknown") return "Balance unavailable";
  if (picked) return way === "owed" ? `${nameOf(picked)} owes you` : `You owe ${nameOf(picked)}`;
  if (way === "settled") return "All settled up";
  return way === "owed" ? "You get back" : "You owe";
}

/** Where the signed-in person stands in a group, and with whom. */
export function GroupStanding(props: Props) {
  const { currency, people, tones, picked, mayPay, onPick, onSettle, onMore } = props;
  const styles = useStyles();
  const net = picked?.net ?? props.net;
  const shown = people.slice(0, SHOWN);
  const more = people.length - shown.length;
  const short = shortNames(shown.map(nameOf));
  return (
    <View style={styles.box}>
      <View accessibilityLiveRegion="polite">
        <Text style={styles.line}>{standingLine(net, picked)}</Text>
        {direction(net) === "unknown" ? null : (
          <BigAmount amount={magnitude(net)} currency={currency} size={42} />
        )}
      </View>
      {people.length > 0 ? (
        <>
          <View style={styles.bar}>
            {shown.map((item, index) => (
              <Part
                key={item.person.id}
                item={item}
                short={short(nameOf(item))}
                currency={currency}
                tone={tones.get(item.person.id) ?? 1}
                first={index === 0}
                last={index === shown.length - 1 && more === 0}
                state={!picked ? "all" : picked.person.id === item.person.id ? "picked" : "faded"}
                onPress={() => onPick(picked?.person.id === item.person.id ? null : item.person.id)}
              />
            ))}
            {more > 0 ? (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={`${more} more ${more === 1 ? "person" : "people"}`}
                onPress={onMore}
                style={styles.more}
              >
                <Text style={styles.moreText}>{`+${more}`}</Text>
              </Pressable>
            ) : null}
          </View>
          <Button title={mayPay ? actionFor(picked) : "Settle up"} onPress={onSettle} />
        </>
      ) : null}
    </View>
  );
}

function actionFor(picked: PersonNet | null): string {
  if (!picked) return "Settle up";
  return direction(picked.net) === "owed"
    ? `Record payment from ${nameOf(picked)}`
    : `Pay ${nameOf(picked)}`;
}

function Part({
  item,
  short,
  currency,
  tone,
  first,
  last,
  state,
  onPress,
}: {
  item: PersonNet;
  /** Their name where there is room for one word. */
  short: string;
  currency: string;
  tone: number;
  first: boolean;
  last: boolean;
  state: "all" | "picked" | "faded";
  onPress: () => void;
}) {
  const styles = useStyles();
  const { fill, ink } = useColors().people[tone];
  const name = nameOf(item);
  const owed = direction(item.net) === "owed";
  const text = formatShort(magnitude(item.net), currency);
  // Wide enough to read whatever the amount; what is left goes by size.
  const grow = Number(minorUnits(magnitude(item.net), currency) ?? 1);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={owed ? `${name} owes you ${text}` : `You owe ${name} ${text}`}
      accessibilityState={{ selected: state === "picked" }}
      onPress={onPress}
      style={[styles.part, { flexGrow: grow }, state === "faded" ? styles.faded : null]}
    >
      <View
        style={[
          styles.fill,
          { backgroundColor: fill },
          first ? styles.first : null,
          last ? styles.last : null,
        ]}
      >
        <Text style={[styles.name, { color: ink }]} numberOfLines={1}>
          {short}
        </Text>
      </View>
      <Text style={styles.word}>{owed ? "owes you" : "you owe"}</Text>
      <Text
        style={owed ? styles.owed : styles.owe}
        numberOfLines={1}
        adjustsFontSizeToFit
        minimumFontScale={0.7}
      >
        {text.slice(currency.length + 1)}
      </Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: 14 },
  line: { fontSize: 16, color: colors.muted },
  bar: { flexDirection: "row", gap: 4 },
  part: { flexBasis: 78, flexShrink: 1, minWidth: 0 },
  faded: { opacity: 0.45 },
  fill: {
    height: 44,
    justifyContent: "center",
    paddingHorizontal: 10,
    marginBottom: 6,
    borderRadius: 5,
  },
  first: { borderTopLeftRadius: 14, borderBottomLeftRadius: 14 },
  last: { borderTopRightRadius: 14, borderBottomRightRadius: 14 },
  name: { fontSize: 14, fontWeight: "700" },
  word: { fontSize: 12, color: colors.muted, paddingLeft: 2 },
  owed: { fontSize: 14, fontWeight: "700", color: colors.owed, paddingLeft: 2 },
  owe: { fontSize: 14, fontWeight: "700", color: colors.owe, paddingLeft: 2 },
  more: {
    width: 52,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 5,
    borderTopRightRadius: 14,
    borderBottomRightRadius: 14,
    backgroundColor: colors.surface,
  },
  moreText: { fontSize: 14, fontWeight: "700", color: colors.text },
}));
