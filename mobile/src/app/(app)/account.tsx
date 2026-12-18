import { Stack } from "expo-router";
import { useState } from "react";
import { Alert, StyleSheet, Text, View } from "react-native";

import { session } from "../../auth/session";
import { useSession } from "../../auth/useSession";
import { Button } from "../../ui/Button";
import { Screen } from "../../ui/Screen";
import { colors, space } from "../../ui/theme";

export default function Account() {
  const state = useSession();
  const [busy, setBusy] = useState(false);
  if (state.status !== "signedIn") return null;
  const { user } = state;

  function signOutEverywhere() {
    Alert.alert(
      "Sign out everywhere?",
      "You'll be signed out on every phone and computer, including this one.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Sign out everywhere",
          style: "destructive",
          onPress: () => {
            setBusy(true);
            void session.signOutEverywhere();
          },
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
      <Button
        title="Sign out"
        variant="secondary"
        busy={busy}
        onPress={() => {
          setBusy(true);
          void session.signOut();
        }}
      />
      <Button title="Sign out everywhere" variant="danger" disabled={busy} onPress={signOutEverywhere} />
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
