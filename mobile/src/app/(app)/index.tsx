import { Link, Stack } from "expo-router";
import { StyleSheet, Text } from "react-native";

import { useSession } from "../../auth/useSession";
import { Screen } from "../../ui/Screen";
import { colors } from "../../ui/theme";

export default function Home() {
  const state = useSession();
  const name = state.status === "signedIn" ? state.user.display_name : "";

  return (
    <Screen>
      <Stack.Screen options={{ title: "QRZA" }} />
      <Text style={styles.title}>Salaam, {name}</Text>
      <Text style={styles.muted}>Split bills, track who owes whom, settle up.</Text>
      <Link href="/account" style={styles.link}>
        Account
      </Link>
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  link: {
    minHeight: 44,
    paddingVertical: 12,
    fontSize: 16,
    color: colors.primary,
    textAlignVertical: "center",
  },
});
