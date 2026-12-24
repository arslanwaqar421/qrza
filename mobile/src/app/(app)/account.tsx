import { Stack, useRouter } from "expo-router";
import { useState } from "react";
import { Alert, StyleSheet, Text, View } from "react-native";

import { SignedOutError } from "../../api/errors";
import { session } from "../../auth/session";
import { useSession } from "../../auth/useSession";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { colors, space } from "../../ui/theme";

const EVERYWHERE_FAILED = "Couldn't sign out your other devices. Check your connection and try again.";

export default function Account() {
  const router = useRouter();
  const state = useSession();
  const [busy, setBusy] = useState<"signOut" | "everywhere" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  if (state.status !== "signedIn") return null;
  const { user } = state;

  async function endEverywhere() {
    setBusy("everywhere");
    setNotice(null);
    try {
      // The router leaves this screen once the session ends.
      await session.signOutEverywhere();
    } catch (error) {
      // SignedOutError: the session already ended, and the router moves on.
      if (error instanceof SignedOutError) return;
      setNotice(EVERYWHERE_FAILED);
      setBusy(null);
    }
  }

  function confirmEverywhere() {
    Alert.alert(
      "Sign out everywhere?",
      "You'll be signed out on every phone and computer, including this one.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Sign out everywhere",
          style: "destructive",
          onPress: () => void endEverywhere(),
        },
      ],
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Account" }} />
      <View style={styles.card}>
        <Text style={styles.name}>{user.display_name}</Text>
        {user.email ? <Text style={styles.muted}>{user.email}</Text> : null}
      </View>
      <Notice message={notice} />
      <Button
        title="Edit profile"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/profile")}
      />
      <Button
        title="Payment accounts"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/payment-accounts")}
      />
      <Button
        title="Notification settings"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/notification-preferences")}
      />
      <Button
        title="Change password"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/change-password")}
      />
      <Button
        title="Google sign-in"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/google-sign-in")}
      />
      <Button
        title="Sign out"
        variant="secondary"
        busy={busy === "signOut"}
        disabled={busy !== null}
        onPress={() => {
          setBusy("signOut");
          void session.signOut();
        }}
      />
      <Button
        title="Sign out everywhere"
        variant="danger"
        busy={busy === "everywhere"}
        disabled={busy !== null}
        onPress={confirmEverywhere}
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  card: {
    gap: space.xs,
    padding: space.md,
    borderRadius: 8,
    backgroundColor: colors.surface,
  },
  name: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
});
