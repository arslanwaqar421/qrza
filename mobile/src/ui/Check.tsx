import { Pressable, Text, View } from "react-native";

import { makeStyles, space } from "./theme";

type Props = {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  /** A problem with this line, shown under it and read with it. */
  error?: string;
};

/** A box to tick, with its label. */
export function Check({ label, checked, onChange, disabled = false, error }: Props) {
  const styles = useStyles();
  return (
    <View style={styles.field}>
      <Pressable
        accessibilityRole="checkbox"
        accessibilityLabel={error ? `${label}, ${error}` : label}
        accessibilityState={{ checked, disabled }}
        disabled={disabled}
        onPress={() => onChange(!checked)}
        style={[styles.row, disabled ? styles.off : null]}
      >
        <View style={[styles.box, checked ? styles.checked : null]}>
          {checked ? <Text style={styles.mark}>✓</Text> : null}
        </View>
        <Text style={styles.label}>{label}</Text>
      </Pressable>
      {error ? (
        <Text style={styles.error} accessibilityLiveRegion="polite">
          {error}
        </Text>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  field: { gap: space.xs },
  row: { minHeight: 44, flexDirection: "row", alignItems: "center", gap: 12 },
  off: { opacity: 0.6 },
  box: {
    width: 24,
    height: 24,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.muted,
    alignItems: "center",
    justifyContent: "center",
  },
  checked: { backgroundColor: colors.button, borderColor: colors.button },
  mark: { color: colors.onButton, fontSize: 16, fontWeight: "700" },
  label: { flex: 1, fontSize: 16, color: colors.text },
  error: { fontSize: 13, color: colors.danger },
}));
