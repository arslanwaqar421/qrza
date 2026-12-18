import { Link } from "expo-router";
import { useState } from "react";
import { StyleSheet, Text } from "react-native";

import { messageFor } from "../api/errors";
import { session } from "../auth/session";
import { emailError, normaliseEmail } from "../auth/validation";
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

  async function submit() {
    const found = {
      email: emailError(email),
      password: password ? undefined : "Enter your password.",
    };
    setErrors(found);
    setNotice(null);
    if (found.email || found.password) return;
    setBusy(true);
    try {
      // The router moves to the app once the session is signed in.
      await session.signIn(normaliseEmail(email), password);
    } catch (error) {
      setNotice(messageFor(error));
      setBusy(false);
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
        maxLength={254}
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
        maxLength={512}
        onSubmitEditing={submit}
      />
      <Button title="Sign in" onPress={submit} busy={busy} />
      <Link href="/sign-up" replace style={styles.link}>
        New to QRZA? Create an account
      </Link>
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 26, fontWeight: "700", color: colors.text },
  link: { fontSize: 15, color: colors.primary, textAlign: "center", paddingVertical: 8 },
});
