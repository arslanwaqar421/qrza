import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { requestDeletion } from "../../api/account";
import { ApiError, messageFor, SignedOutError } from "../../api/errors";
import { formatMoment } from "../../data/dates";
import { Button } from "../../ui/Button";
import { ConfirmPassword } from "../../ui/ConfirmPassword";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { makeStyles, space } from "../../ui/theme";

const CONSEQUENCES = [
  "You're signed out on every device right away.",
  "You have 30 days to change your mind: sign in again to cancel.",
  'After that your name becomes "Deleted user", and your contact details and payment accounts are erased for good.',
  "Shared expenses, debts and payments stay for the other people.",
];

/** Ask for the signed-in person's account to be deleted in 30 days. */
export default function DeleteAccount() {
  const styles = useStyles();
  const [notice, setNotice] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second press can't send twice.
  const inFlight = useRef(false);

  async function send() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      // The router leaves this screen once the session ends.
      const deletionAt = await requestDeletion();
      Alert.alert(
        "Deletion requested",
        `Your account will be deleted on ${formatMoment(deletionAt)}. Sign in before then to cancel.`,
      );
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const old = error instanceof ApiError && error.code === "reauthentication_required";
      setNeedsPassword(old);
      if (!old) {
        const message = messageFor(error);
        setNotice(message);
        AccessibilityInfo.announceForAccessibility(message);
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  function confirm() {
    Alert.alert(
      "Delete your account?",
      "You'll be signed out everywhere, and it will be deleted in 30 days unless you sign in and cancel.",
      [
        { text: "Keep my account", style: "cancel" },
        { text: "Request deletion", style: "destructive", onPress: () => void send() },
      ],
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Delete account" }} />
      <View style={styles.list}>
        {CONSEQUENCES.map((line) => (
          <Text key={line} style={styles.line}>
            {`\u2022  ${line}`}
          </Text>
        ))}
      </View>
      <Notice message={notice} />
      {needsPassword ? (
        <>
          <ConfirmPassword
            message="For your security, confirm your password to delete your account."
            unavailableMessage="Sign out, sign in again and come back to delete your account."
            onConfirmed={send}
            onCancel={() => setNeedsPassword(false)}
          />
          <Text style={styles.muted}>
            No password? Sign out, sign in with Google and come back within five minutes.
          </Text>
        </>
      ) : (
        <Button title="Request deletion" variant="danger" busy={busy} disabled={busy} onPress={confirm} />
      )}
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  list: { gap: space.xs },
  line: { fontSize: 16, lineHeight: 23, color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
}));
