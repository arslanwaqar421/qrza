import { Link } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text } from "react-native";

import { ApiError, messageFor } from "../api/errors";
import { session } from "../auth/session";
import { EMAIL_MAX, emailError, normaliseEmail, SIGN_IN_PASSWORD_MAX } from "../auth/validation";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { colors } from "../ui/theme";

export default function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second tap or Enter can't send twice.
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
    const found = {
      email: emailError(email),
      password: password ? undefined : "Enter your password.",
    };
    setErrors(found);
    setNotice(null);
    const firstError = found.email ?? found.password;
    if (firstError) {
      AccessibilityInfo.announceForAccessibility(firstError);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    let signedIn = false;
    try {
      // The router moves to the app once the session is signed in.
      await session.signIn(normaliseEmail(email), password);
      signedIn = true;
    } catch (error) {
      const message = messageFor(error);
      if (error instanceof ApiError && error.code === "invalid_credentials") setPassword("");
      setNotice(message);
      setBusy(false);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (!signedIn) inFlight.current = false;
    }
  }

  return (
    <Screen>
      <Text style={styles.title}>Sign in to QRZA</Text>
      <Notice message={notice} />
      <TextField
        label="Email"
        value={email}
        onChangeText={setEmail}
        error={errors.email}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="email"
        keyboardType="email-address"
        textContentType="username"
        maxLength={EMAIL_MAX}
      />
      <TextField
        label="Password"
        value={password}
        onChangeText={setPassword}
        error={errors.password}
        secureTextEntry
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="current-password"
        textContentType="password"
        maxLength={SIGN_IN_PASSWORD_MAX}
        onSubmitEditing={submit}
      />
      <Button title="Sign in" onPress={submit} busy={busy} />
      <Link href="/forgot-password" style={styles.link}>
        Forgot your password?
      </Link>
      <Link href="/sign-up" replace style={styles.link}>
        New to QRZA? Create an account
      </Link>
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 26, fontWeight: "700", color: colors.text },
  link: {
    minHeight: 44,
    paddingVertical: 12,
    fontSize: 15,
    color: colors.primary,
    textAlign: "center",
    textAlignVertical: "center",
  },
});
