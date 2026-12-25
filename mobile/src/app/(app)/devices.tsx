import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Alert, Linking, StyleSheet, Text, View } from "react-native";

import { ApiError, messageFor, SignedOutError } from "../../api/errors";
import { type DeviceSession, deviceLabel, listSessions, placeLabel, signOutSession } from "../../api/sessions";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { colors, space } from "../../ui/theme";

function when(timestamp: string): string {
  return new Date(timestamp).toLocaleString();
}

/** Where the person is signed in, with a way to sign another device out. */
export default function Devices() {
  const query = useQuery(listSessions);
  const sessions = query.data;
  const [signingOut, setSigningOut] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function signOut(id: string, label: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    setSigningOut(id);
    setNotice(null);
    try {
      await signOutSession(id);
      AccessibilityInfo.announceForAccessibility(`${label} signed out`);
      query.reload();
    } catch (error) {
      // SignedOutError: this session ended, and the router moves on.
      if (error instanceof SignedOutError) return;
      // Already signed out from somewhere else: just show what is left.
      if (error instanceof ApiError && error.code === "session_not_found") query.reload();
      else setNotice(messageFor(error));
    } finally {
      inFlight.current = false;
      setSigningOut(null);
    }
  }

  function confirmSignOut(id: string, label: string) {
    Alert.alert(`Sign out ${label}?`, "That device will need to sign in again.", [
      { text: "Cancel", style: "cancel" },
      { text: "Sign out", style: "destructive", onPress: () => void signOut(id, label) },
    ]);
  }

  function card(item: DeviceSession) {
    const label = deviceLabel(item);
    const place = placeLabel(item);
    return (
      <View key={item.id} style={styles.card}>
        <Text style={styles.title}>{label}</Text>
        {item.current ? <Text style={styles.current}>This device</Text> : null}
        {place ? <Text style={styles.place}>{place}</Text> : null}
        <Text style={styles.muted}>Signed in {when(item.created_at)}</Text>
        <Text style={styles.muted}>Last used {when(item.last_used_at)}</Text>
        {item.current ? null : (
          <Button
            title="Sign out"
            accessibilityLabel={`Sign out ${label}`}
            variant="danger"
            busy={signingOut === item.id}
            disabled={signingOut !== null}
            onPress={() => confirmSignOut(item.id, label)}
          />
        )}
      </View>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Signed-in devices" }} />
      <Notice message={notice} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={sessions !== undefined}
        onRetry={query.reload}
      >
        {sessions?.map(card)}
        {sessions?.every((item) => item.current) ? (
          <Text style={styles.muted}>No other signed-in devices.</Text>
        ) : null}
        {sessions?.some(placeLabel) ? (
          <>
            <Text style={styles.muted}>
              Places are estimated and can be off, most of all on mobile data.
            </Text>
            {/* DB-IP's licence asks for this link wherever a place is shown. */}
            <Text
              style={styles.link}
              accessibilityRole="link"
              onPress={() => void Linking.openURL("https://db-ip.com").catch(() => {})}
            >
              IP Geolocation by DB-IP
            </Text>
          </>
        ) : null}
      </Loadable>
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
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  current: { fontSize: 14, fontWeight: "600", color: colors.primary },
  place: { fontSize: 14, color: colors.text },
  link: { fontSize: 14, color: colors.muted, textDecorationLine: "underline" },
  muted: { fontSize: 14, color: colors.muted },
});
