import { Pressable, ScrollView, Text, View } from "react-native";

import { formatShort } from "../data/money";
import { shortNames } from "../data/names";
import { minorUnits } from "../data/settleUp";
import { initials, Picture } from "./Picture";
import { makeStyles, useColors } from "./theme";

/** More people than this scroll sideways, so the keys stay in reach. */
const FIT = 5;

export type SplitPerson = {
  id: string;
  name: string;
  /** For the initials, where the name shown is "You". */
  fullName: string;
  avatarId?: string | null;
  included: boolean;
  /** Decimal text from the server; undefined until it answers. */
  share?: string;
  /** Why they can't be on it. */
  problem?: string;
};

type Props = {
  people: SplitPerson[];
  tones: Map<string, number>;
  currency: string;
  disabled: boolean;
  onToggle: (userId: string) => void;
};

/** Who shares the expense and each one's part of it. A tap takes someone in or out. */
export function SplitPeople({ people, tones, currency, disabled, onToggle }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const sharing = people.filter((person) => person.included);
  const known = sharing.every((person) => person.share !== undefined);
  const part = (person: SplitPerson) =>
    known ? Number(minorUnits(person.share ?? "", currency) ?? 1) : 1;
  const short = shortNames(people.map((person) => person.name));
  const faces = people.map((person) => (
    <Face
      key={person.id}
      person={person}
      short={short(person.name)}
      tone={tones.get(person.id) ?? 1}
      currency={currency}
      disabled={disabled}
      wide={people.length <= FIT}
      onPress={() => onToggle(person.id)}
    />
  ));
  return (
    <View style={styles.box}>
      <View
        style={styles.bar}
        accessibilityElementsHidden
        importantForAccessibility="no-hide-descendants"
        aria-hidden
      >
        {sharing.map((person) => (
          <View
            key={person.id}
            style={{
              flex: part(person),
              backgroundColor: colors.people[tones.get(person.id) ?? 1].fill,
            }}
          />
        ))}
      </View>
      {people.length <= FIT ? (
        <View style={styles.row}>{faces}</View>
      ) : (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          keyboardShouldPersistTaps="handled"
        >
          {faces}
        </ScrollView>
      )}
    </View>
  );
}

function Face({
  person,
  short,
  tone,
  currency,
  disabled,
  wide,
  onPress,
}: {
  person: SplitPerson;
  short: string;
  tone: number;
  currency: string;
  disabled: boolean;
  wide: boolean;
  onPress: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  const { name, included, share, problem } = person;
  const figure = share === undefined ? "–" : formatShort(share, currency);
  return (
    <Pressable
      accessibilityRole="checkbox"
      accessibilityLabel={problem ? `${name}, ${problem}` : name}
      accessibilityValue={{ text: !included ? "Not in" : share === undefined ? "" : figure }}
      accessibilityState={{ checked: included, disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [wide ? styles.wide : styles.face, pressed ? styles.pressed : null]}
    >
      {included ? (
        <Picture
          name={person.fullName}
          id={person.avatarId}
          kind="person"
          size={40}
          tone={colors.people[tone]}
        />
      ) : (
        <View style={styles.out}>
          <Text style={styles.outText} allowFontScaling={false}>
            {initials(person.fullName)}
          </Text>
        </View>
      )}
      <Text style={styles.name} numberOfLines={1}>
        {short}
      </Text>
      <Text
        style={problem ? styles.problem : styles.share}
        numberOfLines={1}
        adjustsFontSizeToFit
        minimumFontScale={0.7}
      >
        {included ? figure.replace(`${currency} `, "") : "Not in"}
      </Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: 10 },
  bar: {
    height: 26,
    flexDirection: "row",
    gap: 4,
    borderRadius: 13,
    overflow: "hidden",
    backgroundColor: colors.surface,
  },
  row: { flexDirection: "row" },
  wide: { flex: 1, minHeight: 88, alignItems: "center", paddingVertical: 4, gap: 2 },
  face: { width: 76, minHeight: 88, alignItems: "center", paddingVertical: 4, gap: 2 },
  pressed: { opacity: 0.6 },
  out: {
    width: 40,
    height: 40,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 20,
    borderWidth: 2,
    borderStyle: "dashed",
    borderColor: colors.muted,
  },
  outText: { fontSize: 14, fontWeight: "700", color: colors.muted },
  name: { fontSize: 14, fontWeight: "600", color: colors.text },
  share: { fontSize: 14, color: colors.muted, fontVariant: ["tabular-nums"] },
  problem: { fontSize: 14, color: colors.danger },
}));
