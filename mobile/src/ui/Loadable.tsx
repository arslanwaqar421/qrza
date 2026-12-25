import type { ReactNode } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { messageFor } from "../api/errors";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { makeStyles, space } from "./theme";

type Props = {
  loading: boolean;
  error: unknown;
  hasData: boolean;
  onRetry: () => void;
  children: ReactNode;
};

/**
 * A spinner on first load, an error with a retry, or the screen's content.
 * A failed refetch keeps the content and shows the error with a retry above it.
 */
export function Loadable({ loading, error, hasData, onRetry, children }: Props) {
  const styles = useStyles();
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
  if (error) {
    return (
      <>
        <View style={styles.stale}>
          <Notice message={messageFor(error)} />
          <Button title="Try again" variant="secondary" onPress={onRetry} />
        </View>
        {children}
      </>
    );
  }
  return <>{children}</>;
}

const useStyles = makeStyles((colors) => ({
  box: { paddingVertical: space.lg, gap: space.md, alignItems: "stretch" },
  stale: { gap: space.xs, marginBottom: space.md },
  message: { fontSize: 15, color: colors.muted, textAlign: "center" },
}));
