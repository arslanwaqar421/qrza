import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { Button } from "../ui/Button";
import { colors, space } from "../ui/theme";

export default function RootLayout() {
  const state = useSession();

  useEffect(() => {
    void session.restore();
  }, []);

  if (state.status === "loading") {
    return (
      <View style={styles.center}>
        <ActivityIndicator accessibilityLabel="Loading" />
      </View>
    );
  }

  if (state.status === "unreachable") {
    return (
      <View style={styles.center}>
        <Text style={styles.title}>{"Can't reach QRZA"}</Text>
        <Text style={styles.muted}>Check your connection, then try again.</Text>
        <Button title="Try again" onPress={() => void session.restore()} />
        <Button title="Sign out" variant="secondary" onPress={() => void session.signOut()} />
        <StatusBar style="auto" />
      </View>
    );
  }

  const signedIn = state.status === "signedIn";
  return (
    <>
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Protected guard={signedIn} redirectTo="sign-in">
          <Stack.Screen name="(app)" />
        </Stack.Protected>
        <Stack.Protected guard={!signedIn} redirectTo="(app)">
          <Stack.Screen name="sign-in" />
          <Stack.Screen name="sign-up" />
        </Stack.Protected>
      </Stack>
      <StatusBar style="auto" />
    </>
  );
}

const styles = StyleSheet.create({
  center: {
    flex: 1,
    alignItems: "stretch",
    justifyContent: "center",
    gap: space.md,
    padding: space.lg,
    backgroundColor: colors.background,
  },
  title: { fontSize: 22, fontWeight: "700", color: colors.text, textAlign: "center" },
  muted: { fontSize: 15, color: colors.muted, textAlign: "center" },
});
