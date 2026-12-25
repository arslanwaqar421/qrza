import { Figtree_400Regular } from "@expo-google-fonts/figtree/400Regular";
import { Figtree_500Medium } from "@expo-google-fonts/figtree/500Medium";
import { Figtree_600SemiBold } from "@expo-google-fonts/figtree/600SemiBold";
import { Figtree_700Bold } from "@expo-google-fonts/figtree/700Bold";
import { Gabarito_500Medium } from "@expo-google-fonts/gabarito/500Medium";
import { Gabarito_600SemiBold } from "@expo-google-fonts/gabarito/600SemiBold";
import { useFonts } from "expo-font";
import { Stack, useRouter } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { startExportCleanup } from "../exports/exportFile";
import { pendingLinks } from "../links/pendingLinks";
import { enablePush, startPush } from "../notifications/push";
import { Button } from "../ui/Button";
import { headerStyle, makeStyles, space, useColors } from "../ui/theme";

const FONT_FILES = {
  Figtree_400Regular,
  Figtree_500Medium,
  Figtree_600SemiBold,
  Figtree_700Bold,
  Gabarito_500Medium,
  Gabarito_600SemiBold,
};

export default function RootLayout() {
  const styles = useStyles();
  const colors = useColors();
  const state = useSession();
  const [fontsLoaded, fontsError] = useFonts(FONT_FILES);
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

  // Without the fonts (a file that can't be read) the app still opens, in the phone's own.
  const waitingForFonts = !fontsLoaded && !fontsError;
  if (state.status === "loading" || waitingForFonts) {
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

  const linkScreen = { headerShown: true } as const;
  return (
    <>
      <Stack screenOptions={{ ...headerStyle(colors), headerShown: false }}>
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

const useStyles = makeStyles((colors) => ({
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
}));
