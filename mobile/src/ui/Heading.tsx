import type { ReactNode } from "react";
import { Text, View } from "react-native";

import { makeStyles } from "./theme";

/** The title of a tab's own screen, with an optional action beside it. */
export function Heading({ children, action }: { children: string; action?: ReactNode }) {
  const styles = useStyles();
  return (
    <View style={styles.line}>
      <Text style={styles.title} accessibilityRole="header">
        {children}
      </Text>
      {action}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  line: { minHeight: 44, flexDirection: "row", alignItems: "center", gap: 12 },
  title: { flex: 1, fontSize: 28, fontWeight: "700", color: colors.text },
}));
