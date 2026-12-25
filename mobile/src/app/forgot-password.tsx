import { Link, Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { forgotPassword } from "../api/account";
import { messageFor } from "../api/errors";
import { EMAIL_MAX, emailError, normaliseEmail } from "../auth/validation";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { makeStyles } from "../ui/theme";

/**
 * Ask for a password reset link by email. The answer is the same whether or
 * not an account uses the address, so the screen never says which.
 */
export default function ForgotPassword() {
  const styles = useStyles();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
    const found = emailError(email);
    setError(found);
    setNotice(null);
    if (found) {
      AccessibilityInfo.announceForAccessibility(found);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      await forgotPassword(normaliseEmail(email));
      setSent(true);
      AccessibilityInfo.announceForAccessibility("Check your email");
    } catch (failure) {
      const message = messageFor(failure);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Forgot password" }} />
      <Text style={styles.title}>Reset your password</Text>
      {sent ? (
        <Text style={styles.body} accessibilityRole="alert">
          If an account uses that email, a link to reset its password is on its way. The link works
          for a short time; open it on this phone to choose a new password.
        </Text>
      ) : (
        <>
          <Text style={styles.muted}>
            {"Enter your account's email and we'll send you a link to choose a new password."}
          </Text>
          <Notice message={notice} />
          <TextField
            label="Email"
            value={email}
            onChangeText={setEmail}
            error={error}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="email"
            keyboardType="email-address"
            textContentType="username"
            maxLength={EMAIL_MAX}
            onSubmitEditing={submit}
          />
          <Button title="Send reset link" onPress={submit} busy={busy} />
        </>
      )}
      <Link href="/sign-in" replace style={styles.link}>
        Back to sign in
      </Link>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  link: {
    minHeight: 44,
    paddingVertical: 12,
    fontSize: 15,
    fontWeight: "600",
    color: colors.primary,
    textAlign: "center",
    textAlignVertical: "center",
  },
}));
