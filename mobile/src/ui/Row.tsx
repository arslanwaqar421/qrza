import type { ReactNode } from "react";
import {
  type AccessibilityState,
  ActivityIndicator,
  Pressable,
  Text,
  View,
} from "react-native";

import { Icon, type IconName } from "./Icon";
import type { Tone } from "./MoneyRow";
import { makeStyles, space, useColors } from "./theme";

type Props = {
  title: string;
  /** Shown before the title, such as a picture. */
  leading?: ReactNode;
  icon?: IconName;
  subtitle?: string;
  detail?: string;
  /** Which way the money in `detail`, or in `subtitle` without it, points: its colour. */
  tone?: Tone;
  onPress?: () => void;
  /** Pressing does something here instead of opening another screen. */
  acts?: boolean;
  /** It takes something away. */
  danger?: boolean;
  /** Something new to see. */
  dot?: boolean;
  disabled?: boolean;
  busy?: boolean;
  /** What pressing does, read by screen readers when it isn't obvious. */
  accessibilityHint?: string;
  /** What a screen reader says for the row; by default its title, subtitle and detail. */
  accessibilityLabel?: string;
  /** For example `{ expanded }` on a row that shows or hides more below it. */
  accessibilityState?: AccessibilityState;
};

/** One line in a list; pressable when it leads somewhere. */
export function Row({
  title,
  leading,
  icon,
  subtitle,
  detail,
  tone,
  onPress,
  acts = false,
  danger = false,
  dot = false,
  disabled = false,
  busy = false,
  accessibilityHint,
  accessibilityLabel,
  accessibilityState,
}: Props) {
  const styles = useStyles();
  const colors = useColors();
  const expanded = accessibilityState?.expanded;
  const end: IconName | null =
    expanded !== undefined ? (expanded ? "up" : "down") : onPress && !acts ? "forward" : null;
  const body = (
    <>
      {leading}
      {icon ? <Icon name={icon} color={danger ? colors.danger : colors.primary} size={22} /> : null}
      <View style={styles.text}>
        <Text style={[styles.title, danger ? styles.danger : null]} numberOfLines={2}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={[styles.subtitle, tone && !detail ? styles[tone] : null]} numberOfLines={2}>
            {subtitle}
          </Text>
        ) : null}
      </View>
      {detail ? <Text style={[styles.detail, tone ? styles[tone] : null]}>{detail}</Text> : null}
      {dot ? <View style={styles.dot} /> : null}
      {busy ? (
        <ActivityIndicator color={colors.primary} />
      ) : end ? (
        <Icon name={end} color={colors.muted} size={18} />
      ) : null}
    </>
  );
  if (!onPress) {
    // With its own label the row is read as one item.
    return accessibilityLabel ? (
      <View style={styles.row} accessible accessibilityLabel={accessibilityLabel}>
        {body}
      </View>
    ) : (
      <View style={styles.row}>{body}</View>
    );
  }
  const inactive = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? [title, subtitle, detail].filter(Boolean).join(", ")}
      accessibilityHint={accessibilityHint}
      accessibilityState={{ ...accessibilityState, disabled: inactive, busy }}
      disabled={inactive}
      onPress={onPress}
      style={({ pressed }) => [
        styles.row,
        pressed ? styles.pressed : null,
        disabled ? styles.off : null,
      ]}
    >
      {body}
    </Pressable>
  );
}

/** Something to know, by its name: "Date", "24 Dec 2026". */
export function Fact({
  label,
  note,
  value,
  tone,
}: {
  label: string;
  /** What the label alone doesn't say. */
  note?: string;
  value: string;
  tone?: Tone;
}) {
  const styles = useStyles();
  return (
    <View
      style={styles.row}
      accessible
      accessibilityLabel={[label, note, value].filter(Boolean).join(", ")}
    >
      <View style={styles.fact}>
        <Text style={styles.label}>{label}</Text>
        {note ? <Text style={styles.subtitle}>{note}</Text> : null}
      </View>
      <Text style={[styles.value, tone ? styles[tone] : null]}>{value}</Text>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  row: {
    minHeight: 56,
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  pressed: { opacity: 0.6 },
  off: { opacity: 0.5 },
  text: { flex: 1, gap: 2 },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  danger: { color: colors.danger },
  subtitle: { fontSize: 14, color: colors.muted },
  detail: { maxWidth: "50%", fontSize: 15, textAlign: "right", color: colors.muted },
  owed: { fontWeight: "700", color: colors.owed, fontVariant: ["tabular-nums"] },
  owe: { fontWeight: "700", color: colors.owe, fontVariant: ["tabular-nums"] },
  none: { fontWeight: "700", color: colors.text, fontVariant: ["tabular-nums"] },
  dot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.button, marginRight: 2 },
  fact: { flexShrink: 0, maxWidth: "50%", gap: 2 },
  label: { fontSize: 16, color: colors.muted },
  value: {
    flex: 1,
    marginLeft: space.sm,
    fontSize: 16,
    fontWeight: "600",
    textAlign: "right",
    color: colors.text,
  },
}));
