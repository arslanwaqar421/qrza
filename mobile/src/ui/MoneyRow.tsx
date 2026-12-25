import type { ReactNode } from "react";
import { Pressable, Text, View } from "react-native";

import { Icon, groupIcon, type IconName } from "./Icon";
import { Picture } from "./Picture";
import { makeStyles, useColors } from "./theme";

/** An icon on its tile, or a group's own picture. */
export function Tile({ icon }: { icon: IconName }) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <View style={styles.tile}>
      <Icon name={icon} color={colors.primary} />
    </View>
  );
}

export function GroupTile({ name, imageId }: { name: string; imageId?: string | null }) {
  if (!imageId) return <Tile icon={groupIcon(name)} />;
  return <Picture name={name} id={imageId} kind="group" size={46} />;
}

/** Which way money points for the signed-in person, which gives it its colour. */
export type Tone = "owed" | "owe" | "none";

type Props = {
  leading: ReactNode;
  title: string;
  subtitle: string;
  /** What the amount is, above it: "you get back". Alone when there is no amount. */
  word: string;
  amount?: string;
  tone: Tone;
  accessibilityHint?: string;
  onPress?: () => void;
};

/** One line of a list of groups, expenses or payments, with money at its end. */
export function MoneyRow({
  leading,
  title,
  subtitle,
  word,
  amount,
  tone,
  accessibilityHint,
  onPress,
}: Props) {
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${title}, ${subtitle}, ${amount ? `${word} ${amount}` : word}`}
      accessibilityHint={accessibilityHint}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed ? styles.pressed : null]}
    >
      {leading}
      <View style={styles.text}>
        <Text style={styles.title} numberOfLines={2}>
          {title}
        </Text>
        <Text style={styles.subtitle} numberOfLines={1}>
          {subtitle}
        </Text>
      </View>
      <View style={styles.money}>
        <Text style={styles.subtitle}>{word}</Text>
        {amount ? <Text style={styles[tone]}>{amount}</Text> : null}
      </View>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  row: { minHeight: 68, flexDirection: "row", alignItems: "center", gap: 14, paddingVertical: 8 },
  pressed: { opacity: 0.6 },
  tile: {
    width: 46,
    height: 46,
    borderRadius: 15,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surface,
  },
  text: { flex: 1 },
  title: { fontSize: 17, fontWeight: "600", color: colors.text },
  subtitle: { fontSize: 14, color: colors.muted },
  money: { alignItems: "flex-end", maxWidth: "50%" },
  owed: { fontSize: 17, fontWeight: "700", color: colors.owed, fontVariant: ["tabular-nums"] },
  owe: { fontSize: 17, fontWeight: "700", color: colors.owe, fontVariant: ["tabular-nums"] },
  none: { fontSize: 17, fontWeight: "700", color: colors.muted, fontVariant: ["tabular-nums"] },
}));
