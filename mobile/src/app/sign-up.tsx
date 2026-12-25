import { Link } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { failedFields, messageFor } from "../api/errors";
import { session } from "../auth/session";
import {
  DISPLAY_NAME_MAX,
  displayNameError,
  EMAIL_MAX,
  emailError,
  newPasswordError,
  normaliseEmail,
  PASSWORD_MAX,
  PASSWORD_MIN,
} from "../auth/validation";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { makeStyles } from "../ui/theme";

type Errors = { name?: string; email?: string; password?: string };

// The app's own words for a field the API refused; the server's are never shown.
const FIELD_WORDS = {
  email: "Enter a valid email, like name@example.com.",
  password: `Use ${PASSWORD_MIN} to ${PASSWORD_MAX} characters.`,
  name: `Use at most ${DISPLAY_NAME_MAX} characters, without hidden characters.`,
};

export default function SignUp() {
  const styles = useStyles();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state, so a second tap or Enter can't send twice.
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
    const found: Errors = {
      name: displayNameError(name),
      email: emailError(email),
      password: newPasswordError(password),
    };
    setErrors(found);
    setNotice(null);
    const firstError = found.name ?? found.email ?? found.password;
    if (firstError) {
      AccessibilityInfo.announceForAccessibility(firstError);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    let registered = false;
    try {
      await session.register(normaliseEmail(email), password, name.trim());
      registered = true;
    } catch (error) {
      const failed = failedFields(error);
      setErrors({
        name: failed.includes("display_name") ? FIELD_WORDS.name : undefined,
        email: failed.includes("email") ? FIELD_WORDS.email : undefined,
        password: failed.includes("password") ? FIELD_WORDS.password : undefined,
      });
      const message = messageFor(error);
      setNotice(message);
      setBusy(false);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (!registered) inFlight.current = false;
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
        autoComplete="new-password"
        textContentType="newPassword"
        passwordRules={`minlength: ${PASSWORD_MIN}; maxlength: ${PASSWORD_MAX};`}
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

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 32, fontWeight: "700", color: colors.text, marginTop: 40, marginBottom: 8 },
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
