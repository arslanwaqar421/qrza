import { useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { messageFor, SignedOutError } from "../api/errors";
import { confirmPassword } from "../auth/confirmPassword";
import { useSession } from "../auth/useSession";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { TextField } from "./TextField";
import { makeStyles, space } from "./theme";

/**
 * Sign in again with the password, so the API sees a recent sign-in, then
 * run `onConfirmed` (the action that needed it). The wording is the caller's.
 */
export function ConfirmPassword({
  message,
  unavailableMessage,
  onConfirmed,
  onCancel,
}: {
  message: string;
  unavailableMessage: string;
  onConfirmed: () => Promise<void>;
  onCancel: () => void;
}) {
  const styles = useStyles();
  const state = useSession();
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state: a second press would sign in again, ending the
  // fresh sign-in, and repeat the action.
  const inFlight = useRef(false);

  if (state.status !== "signedIn" || state.user.email === null) {
    return <Notice message={unavailableMessage} />;
  }

  async function submit() {
    if (inFlight.current) return;
    if (password === "") {
      setNotice("Enter your password.");
      return;
    }
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await confirmPassword(password);
    } catch (error) {
      if (!(error instanceof SignedOutError)) {
        const text = messageFor(error);
        setNotice(text);
        AccessibilityInfo.announceForAccessibility(text);
      }
      inFlight.current = false;
      setBusy(false);
      return;
    }
    try {
      await onConfirmed();
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <View style={styles.box}>
      <Text style={styles.muted}>{message}</Text>
      <TextField
        label="Password"
        value={password}
        onChangeText={setPassword}
        secureTextEntry
        autoCapitalize="none"
        autoComplete="current-password"
        textContentType="password"
        editable={!busy}
      />
      <Notice message={notice} />
      <Button title="Confirm" onPress={() => void submit()} busy={busy} />
      <Button title="Cancel" variant="secondary" onPress={onCancel} disabled={busy} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: space.xs },
  muted: { fontSize: 14, color: colors.muted },
}));
