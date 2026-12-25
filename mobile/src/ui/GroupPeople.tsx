import { Pressable, Text, View } from "react-native";

import {
  type GroupBalances,
  GROUP_ROLE_LABELS,
  type Participant,
} from "../api/participants";
import { direction, formatShort, magnitude } from "../data/money";
import { Button } from "./Button";
import { Picture } from "./Picture";
import { makeStyles, space, useColors } from "./theme";

type Props = {
  participants: Participant[];
  balances: GroupBalances;
  myId: string | null;
  tones: Map<string, number>;
  /** The one being removed now. */
  removing: string | null;
  /** Given for those the signed-in person may remove. */
  onRemove: (participant: Participant) => (() => void) | undefined;
  onAdd?: () => void;
};

type Line = { id: string; name: string; avatarId?: string | null; role: string; net: string };

/** Everyone in the group, what they do there, and where each stands. */
export function GroupPeople(props: Props) {
  const { participants, balances, myId, tones, removing, onRemove, onAdd } = props;
  const styles = useStyles();
  const nets = new Map(balances.items.map((item) => [item.user_id, item.net]));
  const here = new Set(participants.map((participant) => participant.user_id));
  // Someone who left before their balance was closed still counts.
  const gone: Line[] = balances.items
    .filter((item) => !here.has(item.user_id) && direction(item.net) !== "settled")
    .map((item) => ({
      id: item.user_id,
      name: item.display_name ?? "Former participant",
      role: "No longer in the group",
      net: item.net,
    }));
  const removable = participants.some((participant) => onRemove(participant));

  return (
    <View>
      {participants.map((participant) => (
        <PersonLine
          key={participant.user_id}
          line={{
            id: participant.user_id,
            name: participant.user_id === myId ? "You" : participant.display_name,
            avatarId: participant.avatar_id,
            role:
              removing === participant.user_id ? "Removing…" : GROUP_ROLE_LABELS[participant.role],
            net: nets.get(participant.user_id) ?? "0.00",
          }}
          initialsOf={participant.display_name}
          currency={balances.currency}
          tone={tones.get(participant.user_id) ?? 1}
          onRemove={onRemove(participant)}
        />
      ))}
      {gone.map((line) => (
        <PersonLine
          key={line.id}
          line={line}
          initialsOf={line.name}
          currency={balances.currency}
          tone={3}
        />
      ))}
      <View style={styles.end}>
        {removable ? (
          <Text style={styles.muted}>Tap someone to remove them from the group.</Text>
        ) : null}
        {onAdd ? <Button title="Add people" variant="secondary" onPress={onAdd} /> : null}
      </View>
    </View>
  );
}

function standing(net: string, currency: string, me: boolean) {
  const way = direction(net);
  if (way === "unknown") return { word: "Balance unavailable" };
  if (way === "settled") return { word: "settled up" };
  const amount = formatShort(magnitude(net), currency);
  const owed = way === "owed";
  if (me) return { word: owed ? "get back" : "owe", amount, owed };
  return { word: owed ? "gets back" : "owes", amount, owed };
}

function PersonLine({
  line,
  initialsOf,
  currency,
  tone,
  onRemove,
}: {
  line: Line;
  initialsOf: string;
  currency: string;
  tone: number;
  onRemove?: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  const { word, amount, owed } = standing(line.net, currency, line.name === "You");
  const label = `${line.name}, ${line.role}, ${amount ? `${word} ${amount}` : word}`;
  const body = (
    <>
      <Picture
        name={initialsOf}
        id={line.avatarId}
        kind="person"
        size={42}
        tone={colors.people[tone]}
      />
      <View style={styles.text}>
        <Text style={styles.name} numberOfLines={1}>
          {line.name}
        </Text>
        <Text style={styles.muted}>{line.role}</Text>
      </View>
      <View style={styles.money}>
        <Text style={styles.word}>{word}</Text>
        {amount ? <Text style={owed ? styles.owed : styles.owe}>{amount}</Text> : null}
      </View>
    </>
  );
  if (!onRemove) {
    return (
      <View style={styles.line} accessible accessibilityLabel={label}>
        {body}
      </View>
    );
  }
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint="Removes them from the group"
      onPress={onRemove}
      style={({ pressed }) => [styles.line, pressed ? styles.pressed : null]}
    >
      {body}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  line: { minHeight: 62, flexDirection: "row", alignItems: "center", gap: 14, paddingVertical: 6 },
  pressed: { opacity: 0.6 },
  text: { flex: 1 },
  name: { fontSize: 17, fontWeight: "600", color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
  word: { fontSize: 14, color: colors.muted },
  money: { alignItems: "flex-end" },
  owed: { fontSize: 16, fontWeight: "700", color: colors.owed },
  owe: { fontSize: 16, fontWeight: "700", color: colors.owe },
  end: { gap: 12, marginTop: space.sm },
}));
