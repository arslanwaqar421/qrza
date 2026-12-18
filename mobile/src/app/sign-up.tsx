import { Link } from "expo-router";
import { useState } from "react";
import { StyleSheet, Text } from "react-native";

import { fieldMessages, messageFor } from "../api/errors";
import { session } from "../auth/session";
import {
  displayNameError,
  emailError,
  newPasswordError,
  normaliseEmail,
  PASSWORD_MIN,
} from "../auth/validation";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { colors } from "../ui/theme";

type Errors = { name?: string; email?: string; password?: string };

export default function SignUp() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    const found: Errors = {
      name: displayNameError(name),
      email: emailError(email),
      password: newPasswordError(password),
    };
    setErrors(found);
    setNotice(null);
    if (found.name || found.email || found.password) return;
    setBusy(true);
    try {
      await session.register(normaliseEmail(email), password, name.trim());
    } catch (error) {
      const fields = fieldMessages(error);
      setErrors({ name: fields.display_name, email: fields.email, password: fields.password });
      setNotice(messageFor(error));
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Text style={styles.title}>Create your QRZA account</Text>
      <Notice message={notice} />
      <TextField
        label="Your name"
        value={name}
        onChangeText={setName}
        error={errors.name}
        autoComplete="name"
        textContentType="name"
        maxLength={60}
      />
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
        autoComplete="new-password"
        textContentType="newPassword"
        maxLength={128}
        placeholder={`At least ${PASSWORD_MIN} characters`}
        onSubmitEditing={submit}
      />
      <Button title="Create account" onPress={submit} busy={busy} />
      <Link href="/sign-in" replace style={styles.link}>
        Already have an account? Sign in
      </Link>
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 26, fontWeight: "700", color: colors.text },
  link: { fontSize: 15, color: colors.primary, textAlign: "center", paddingVertical: 8 },
});
