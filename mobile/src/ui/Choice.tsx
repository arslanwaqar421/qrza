import type { ReactNode } from "react";
import { Pressable, Text, View } from "react-native";

import { makeStyles, space } from "./theme";

type Option<T extends string> = { value: T; label: string; leading?: ReactNode };

type Props<T extends string> = {
  label: string;
  options: readonly Option<T>[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
};

/** Pick one of a few options, shown as chips. */
export function Choice<T extends string>({ label, options, value, onChange, disabled }: Props<T>) {
  const styles = useStyles();
  return (
    <View style={styles.field} accessibilityRole="radiogroup" accessibilityLabel={label}>
      <Text style={styles.label} accessible={false} importantForAccessibility="no">
        {label}
      </Text>
      <View style={styles.chips}>
        {options.map((option) => {
          const selected = option.value === value;
          return (
            <Pressable
              key={option.value}
              accessibilityRole="radio"
              accessibilityLabel={option.label}
              accessibilityState={{ checked: selected, disabled: !!disabled }}
              disabled={disabled}
              onPress={() => onChange(option.value)}
              style={[styles.chip, selected ? styles.selected : null, disabled ? styles.off : null]}
            >
              {option.leading}
              <Text style={[styles.chipText, selected ? styles.selectedText : null]}>
                {option.label}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  field: { gap: space.sm },
  label: { fontSize: 14, fontWeight: "600", color: colors.text },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  chip: {
    minHeight: 44,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: 14,
    borderRadius: 15,
    borderWidth: 1,
    borderColor: colors.border,
  },
  selected: { backgroundColor: colors.button, borderColor: colors.button },
  off: { opacity: 0.6 },
  chipText: { fontSize: 15, color: colors.text },
  selectedText: { color: colors.onButton, fontWeight: "600" },
}));
