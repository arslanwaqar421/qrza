import { ActivityIndicator, Pressable, Text } from "react-native";

import { makeStyles, radius, space, useColors } from "./theme";

type Props = {
  title: string;
  /** What a screen reader says, where the title alone isn't clear. */
  accessibilityLabel?: string;
  onPress: () => void;
  busy?: boolean;
  disabled?: boolean;
  variant?: "primary" | "secondary" | "danger";
};

export function Button({ title, accessibilityLabel, onPress, busy = false, disabled = false, variant = "primary" }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const inactive = busy || disabled;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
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
        <ActivityIndicator color={variant === "primary" ? colors.onButton : colors.text} />
      ) : (
        <Text style={[styles.label, variant === "primary" ? styles.onButton : null, variant === "danger" ? styles.dangerLabel : null]}>{title}</Text>
      )}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  base: {
    minHeight: 50,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: space.md,
  },
  primary: { backgroundColor: colors.button },
  secondary: { backgroundColor: colors.surface },
  danger: { backgroundColor: colors.surface },
  inactive: { opacity: 0.6 },
  pressed: { opacity: 0.8 },
  label: { fontSize: 16, fontWeight: "700", color: colors.text },
  onButton: { color: colors.onButton },
  dangerLabel: { color: colors.danger },
}));
