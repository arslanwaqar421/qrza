import type { ReactNode } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { messageFor } from "../api/errors";
import { Button } from "./Button";
import { colors, space } from "./theme";

type Props = {
  loading: boolean;
  error: unknown;
  hasData: boolean;
  onRetry: () => void;
  children: ReactNode;
};

/** A spinner on first load, an error with a retry, or the screen's content. */
export function Loadable({ loading, error, hasData, onRetry, children }: Props) {
  if (!hasData && loading) {
    return (
      <View style={styles.box}>
        <ActivityIndicator accessibilityLabel="Loading" />
      </View>
    );
  }
  if (!hasData && error) {
    return (
      <View style={styles.box}>
        <Text style={styles.message} accessibilityRole="alert">
          {messageFor(error)}
        </Text>
        <Button title="Try again" variant="secondary" onPress={onRetry} />
      </View>
    );
  }
  return <>{children}</>;
}

const styles = StyleSheet.create({
  box: { paddingVertical: space.lg, gap: space.md, alignItems: "stretch" },
  message: { fontSize: 15, color: colors.muted, textAlign: "center" },
});
