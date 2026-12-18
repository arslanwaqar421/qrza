import { StyleSheet, Text } from "react-native";

import { colors } from "./theme";

/** A one-line message above a form, read out by screen readers when it appears. */
export function Notice({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <Text style={styles.text} accessibilityRole="alert" accessibilityLiveRegion="polite">
      {message}
    </Text>
  );
}

const styles = StyleSheet.create({
  text: { fontSize: 14, color: colors.danger },
});
