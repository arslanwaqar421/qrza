import type { ReactNode, Ref } from "react";
import { KeyboardAvoidingView, Platform, RefreshControl, ScrollView, type ScrollViewInstance } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { makeStyles, space } from "./theme";

/** A scrolling screen that keeps fields clear of the keyboard and the notch. */
export function Screen({
  children,
  onRefresh,
  refreshing = false,
  tab = false,
  top,
  bottom,
  scroller,
}: {
  children: ReactNode;
  /** Adds pull-to-refresh. */
  onRefresh?: () => void;
  refreshing?: boolean;
  /** One of the tabs: the bar below keeps clear of the bottom edge by itself. */
  tab?: boolean;
  /** Kept above and below what scrolls. */
  top?: ReactNode;
  bottom?: ReactNode;
  /** To move what scrolls. */
  scroller?: Ref<ScrollViewInstance>;
}) {
  const styles = useStyles();
  return (
    <SafeAreaView
      style={styles.safe}
      edges={tab ? ["top", "left", "right"] : undefined}
    >
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        {top}
        <ScrollView
          ref={scroller}
          style={styles.flex}
          contentContainerStyle={styles.content}
          keyboardShouldPersistTaps="handled"
          contentInsetAdjustmentBehavior="automatic"
          refreshControl={
            onRefresh ? <RefreshControl refreshing={refreshing} onRefresh={onRefresh} /> : undefined
          }
        >
          {children}
        </ScrollView>
        {bottom}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const useStyles = makeStyles((colors) => ({
  safe: { flex: 1, backgroundColor: colors.background },
  flex: { flex: 1 },
  content: { padding: space.lg, gap: space.md },
}));
