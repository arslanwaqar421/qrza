import { useSyncExternalStore } from "react";
import { Platform, Text, View } from "react-native";

import { isUpdateRecommended, subscribeClientUpdate } from "../api/client";
import { makeStyles, radius, space } from "./theme";

/** Shown once the API has said this build is outdated (X-Client-Update). */
export function UpdateBanner() {
  const styles = useStyles();
  const recommended = useSyncExternalStore(
    subscribeClientUpdate,
    isUpdateRecommended,
    isUpdateRecommended,
  );
  if (!recommended) return null;
  const store = Platform.OS === "ios" ? "the App Store" : "Google Play";
  return (
    <View style={styles.banner} accessibilityRole="summary">
      <Text style={styles.title}>Update QRZA</Text>
      <Text style={styles.body}>
        {`A newer version of QRZA is available. Update it from ${store} to keep everything working.`}
      </Text>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  banner: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  body: { fontSize: 15, color: colors.text },
}));
