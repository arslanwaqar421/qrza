import type { ReactNode } from "react";
import { type AccessibilityState, Pressable, Text, View } from "react-native";

import { makeStyles, radius, space } from "./theme";

type Props = {
  title: string;
  /** Shown before the title, such as a picture. */
  leading?: ReactNode;
  subtitle?: string;
  detail?: string;
  onPress?: () => void;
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
  subtitle,
  detail,
  onPress,
  accessibilityHint,
  accessibilityLabel,
  accessibilityState,
}: Props) {
  const styles = useStyles();
  const body = (
    <>
      {leading}
      <View style={styles.text}>
        <Text style={styles.title} numberOfLines={2}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={styles.subtitle} numberOfLines={2}>
            {subtitle}
          </Text>
        ) : null}
      </View>
      {detail ? <Text style={styles.detail}>{detail}</Text> : null}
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
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? [title, subtitle, detail].filter(Boolean).join(", ")}
      accessibilityHint={accessibilityHint}
      accessibilityState={accessibilityState}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed ? styles.pressed : null]}
    >
      {body}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  row: {
    minHeight: 56,
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    paddingVertical: 12,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  pressed: { opacity: 0.7 },
  text: { flex: 1, gap: 2 },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  subtitle: { fontSize: 14, color: colors.muted },
  detail: { fontSize: 14, color: colors.muted },
}));
