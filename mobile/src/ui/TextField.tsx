import { Text, TextInput, type TextInputProps, View } from "react-native";

import { makeStyles, radius, space, useColors } from "./theme";

type Props = TextInputProps & { label: string; error?: string };

export function TextField({ label, error, style, ...input }: Props) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <View style={styles.field}>
      {/* The input carries the label and error for screen readers. */}
      <Text style={styles.label} accessible={false} importantForAccessibility="no">
        {label}
      </Text>
      <TextInput
        accessibilityLabel={label}
        accessibilityHint={error}
        placeholderTextColor={colors.muted}
        style={[styles.input, error ? styles.inputError : null, style]}
        {...input}
      />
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
  label: { fontSize: 14, fontWeight: "600", color: colors.text },
  input: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: 12,
    fontSize: 16,
    color: colors.text,
  },
  inputError: { borderColor: colors.danger },
  error: { fontSize: 13, color: colors.danger },
}));
