import { Text } from "react-native";

import { makeStyles } from "./theme";

/** A one-line message above a form, read out by screen readers when it appears. */
export function Notice({ message }: { message: string | null }) {
  const styles = useStyles();
  if (!message) return null;
  return (
    <Text style={styles.text} accessibilityRole="alert" accessibilityLiveRegion="polite">
      {message}
    </Text>
  );
}

const useStyles = makeStyles((colors) => ({
  text: { fontSize: 14, color: colors.danger },
}));
