import { Pressable, StyleSheet, Text, View } from "react-native";

import { colors, space } from "./theme";

type Props = {
  title: string;
  subtitle?: string;
  detail?: string;
  onPress?: () => void;
  /** What pressing does, read by screen readers when it isn't obvious. */
  accessibilityHint?: string;
};

/** One line in a list; pressable when it leads somewhere. */
export function Row({ title, subtitle, detail, onPress, accessibilityHint }: Props) {
  const body = (
    <>
      <View style={styles.text}>
        <Text style={styles.title} numberOfLines={1}>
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
  if (!onPress) return <View style={styles.row}>{body}</View>;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={[title, subtitle, detail].filter(Boolean).join(", ")}
      accessibilityHint={accessibilityHint}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed ? styles.pressed : null]}
    >
      {body}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: {
    minHeight: 56,
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    paddingVertical: 12,
    paddingHorizontal: space.md,
    borderRadius: 8,
    backgroundColor: colors.surface,
  },
  pressed: { opacity: 0.7 },
  text: { flex: 1, gap: 2 },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  subtitle: { fontSize: 14, color: colors.muted },
  detail: { fontSize: 14, color: colors.muted },
});
