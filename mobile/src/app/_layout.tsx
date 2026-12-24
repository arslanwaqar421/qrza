import { Stack, useRouter } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { startExportCleanup } from "../exports/exportFile";
import { pendingLinks } from "../links/pendingLinks";
import { enablePush, startPush } from "../notifications/push";
import { Button } from "../ui/Button";
import { colors, space } from "../ui/theme";

const linkScreen = { headerShown: true, headerBackButtonDisplayMode: "minimal" } as const;

export default function RootLayout() {
  const state = useSession();
  const [retrying, setRetrying] = useState(false);

  useEffect(() => {
    void session.restore();
  }, []);
  useEffect(() => startPush(), []);
  useEffect(() => startExportCleanup(), []);

  const router = useRouter();
  const signedIn = state.status === "signedIn";
  useEffect(() => {
    // Back to the invitation that sent the person to sign in.
    const resume = signedIn ? pendingLinks.takeInviteResume() : null;
    if (resume) router.navigate(`/${resume}`);
  }, [signedIn, router]);
  const userId = signedIn ? state.user.id : null;
  useEffect(() => {
    // Only a permission granted earlier counts here: nothing is asked at launch.
    if (userId) void enablePush({ ask: false });
  }, [userId]);

  async function retry() {
    setRetrying(true);
    try {
      await session.restore();
    } finally {
      setRetrying(false);
    }
  }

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
        <Button title="Try again" busy={retrying} onPress={() => void retry()} />
        <Button title="Sign out" variant="secondary" onPress={() => void session.signOut()} />
        <StatusBar style="auto" />
      </View>
    );
  }

  return (
    <>
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Protected guard={signedIn} redirectTo="sign-in">
          <Stack.Screen name="(app)" />
        </Stack.Protected>
        <Stack.Protected guard={!signedIn} redirectTo="(app)">
          <Stack.Screen name="sign-in" />
          <Stack.Screen name="sign-up" />
          <Stack.Screen name="forgot-password" options={linkScreen} />
        </Stack.Protected>
        {/* Opened from mails and shared links, signed in or not. */}
        <Stack.Screen name="verify-email" options={linkScreen} />
        <Stack.Screen name="reset-password" options={linkScreen} />
        <Stack.Screen name="group-invite" options={linkScreen} />
        <Stack.Screen name="invite" options={linkScreen} />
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
