import type { ReactNode } from "react";
import { Pressable, Text, View } from "react-native";

import { Icon, type IconName } from "./Icon";
import { makeStyles, useColors } from "./theme";

type Option<T extends string> = { value: T; label: string; icon?: IconName; leading?: ReactNode };

/** Pick one of a list, a line each, with a tick on the one chosen. */
export function Options<T extends string>({
  label,
  options,
  value,
  onChange,
  disabled = false,
}: {
  label: string;
  options: readonly Option<T>[];
  value: T | null;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={label}>
      {options.map((option) => {
        const chosen = option.value === value;
        return (
          <Pressable
            key={option.value}
            accessibilityRole="radio"
            accessibilityLabel={option.label}
            accessibilityState={{ checked: chosen, disabled }}
            disabled={disabled}
            onPress={() => onChange(option.value)}
            style={({ pressed }) => [styles.line, pressed ? styles.pressed : null]}
          >
            {option.leading}
            {option.icon ? <Icon name={option.icon} color={colors.primary} size={22} /> : null}
            <Text style={styles.label}>{option.label}</Text>
            {chosen ? <Icon name="check" color={colors.primary} size={22} weight={2.4} /> : null}
          </Pressable>
        );
      })}
    </View>
  );
}

/** A line that opens something, with what it holds now at its end. */
export function OptionLink({
  label,
  value,
  problem,
  onPress,
}: {
  label: string;
  value: string;
  problem?: string;
  onPress: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${label}, ${value}`}
      accessibilityHint={problem}
      onPress={onPress}
      style={({ pressed }) => [styles.line, pressed ? styles.pressed : null]}
    >
      <Text style={styles.label}>{label}</Text>
      <Text style={problem ? styles.problem : styles.value} numberOfLines={1}>
        {problem ?? value}
      </Text>
      <Icon name="forward" color={colors.muted} size={18} />
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  line: {
    minHeight: 54,
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  pressed: { opacity: 0.6 },
  label: { flex: 1, fontSize: 16, fontWeight: "600", color: colors.text },
  value: { flexShrink: 1, maxWidth: "60%", fontSize: 15, fontWeight: "600", color: colors.primary },
  problem: { flexShrink: 1, maxWidth: "60%", fontSize: 14, color: colors.danger },
}));
