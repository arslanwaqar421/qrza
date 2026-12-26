import { type AccessibilityState, ActivityIndicator, Pressable, Text } from "react-native";

import { makeStyles, useColors } from "./theme";

type Props = {
  title: string;
  onPress: () => void;
  /** It takes something away. */
  danger?: boolean;
  disabled?: boolean;
  busy?: boolean;
  /** What a screen reader says, where the title alone isn't clear. */
  accessibilityLabel?: string;
  accessibilityHint?: string;
  accessibilityState?: AccessibilityState;
};

/** A quiet action in words, beside a heading or under what it is about. */
export function TextButton({
  title,
  onPress,
  danger = false,
  disabled = false,
  busy = false,
  accessibilityLabel,
  accessibilityHint,
  accessibilityState,
}: Props) {
  const styles = useStyles();
  const colors = useColors();
  const inactive = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
      accessibilityHint={accessibilityHint}
      accessibilityState={{ ...accessibilityState, disabled: inactive, busy }}
      disabled={inactive}
      onPress={onPress}
      hitSlop={8}
      style={({ pressed }) => [
        styles.box,
        pressed ? styles.pressed : null,
        inactive ? styles.off : null,
      ]}
    >
      {busy ? (
        <ActivityIndicator color={danger ? colors.danger : colors.primary} />
      ) : (
        <Text style={[styles.text, danger ? styles.danger : null]}>{title}</Text>
      )}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { minHeight: 44, justifyContent: "center" },
  pressed: { opacity: 0.6 },
  off: { opacity: 0.5 },
  text: { fontSize: 15, fontWeight: "700", color: colors.primary },
  danger: { color: colors.danger },
}));
