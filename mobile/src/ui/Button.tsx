import { ActivityIndicator, Pressable, StyleSheet, Text } from "react-native";

import { colors, space } from "./theme";

type Props = {
  title: string;
  onPress: () => void;
  busy?: boolean;
  disabled?: boolean;
  variant?: "primary" | "secondary" | "danger";
  /** What a screen reader says, when the title alone is ambiguous; by default the title. */
  accessibilityLabel?: string;
};

export function Button({
  title,
  onPress,
  busy = false,
  disabled = false,
  variant = "primary",
  accessibilityLabel = title,
}: Props) {
  const inactive = busy || disabled;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: inactive, busy }}
      disabled={inactive}
      onPress={onPress}
      style={({ pressed }) => [
        styles.base,
        styles[variant],
        inactive ? styles.inactive : null,
        pressed ? styles.pressed : null,
      ]}
    >
      {busy ? (
        <ActivityIndicator color={variant === "primary" ? colors.onPrimary : colors.text} />
      ) : (
        <Text style={[styles.label, variant === "primary" ? styles.onPrimary : null]}>{title}</Text>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  base: {
    minHeight: 48,
    borderRadius: 8,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: space.md,
  },
  primary: { backgroundColor: colors.primary },
  secondary: { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border },
  danger: { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.danger },
  inactive: { opacity: 0.6 },
  pressed: { opacity: 0.8 },
  label: { fontSize: 16, fontWeight: "600", color: colors.text },
  onPrimary: { color: colors.onPrimary },
});
