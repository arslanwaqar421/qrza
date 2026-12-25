import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { ApiError, failedFields, messageFor, SignedOutError } from "../../api/errors";
import { changePassword } from "../../api/profile";
import { newPasswordError, PASSWORD_MAX, PASSWORD_MIN, SIGN_IN_PASSWORD_MAX } from "../../auth/validation";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { TextField } from "../../ui/TextField";
import { makeStyles } from "../../ui/theme";

type Errors = { current?: string; password?: string; confirm?: string };

/**
 * Change the password with the current one. The API then signs out every
 * other device; this one stays signed in.
 */
export default function ChangePassword() {
  const styles = useStyles();
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
    const found: Errors = {
      current: current ? undefined : "Enter your current password.",
      password: newPasswordError(password),
      confirm: confirm === password ? undefined : "The passwords don't match.",
    };
    if (!found.password && password === current) {
      found.password = "Choose a password different from the current one.";
    }
    setErrors(found);
    setNotice(null);
    const firstError = found.current ?? found.password ?? found.confirm;
    if (firstError) {
      AccessibilityInfo.announceForAccessibility(firstError);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      await changePassword(current, password);
      setCurrent("");
      setPassword("");
      setConfirm("");
      setDone(true);
      AccessibilityInfo.announceForAccessibility("Password changed");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      if (error instanceof ApiError && error.code === "invalid_current_password") {
        setCurrent("");
        setErrors({ current: messageFor(error) });
      } else if (failedFields(error).includes("new_password")) {
        setErrors({ password: `Use ${PASSWORD_MIN} to ${PASSWORD_MAX} characters.` });
      }
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Screen>
        <Stack.Screen options={{ title: "Change password" }} />
        <Text style={styles.title}>Password changed</Text>
        <Text style={styles.body} accessibilityRole="alert">
          Every other phone and computer signed in to your account has been signed out. You stay
          signed in here.
        </Text>
      </Screen>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Change password" }} />
      <Text style={styles.muted}>
        {`Use at least ${PASSWORD_MIN} characters. Every other device signed in to your account will be signed out.`}
      </Text>
      <Notice message={notice} />
      <TextField
        label="Current password"
        value={current}
        onChangeText={setCurrent}
        error={errors.current}
        secureTextEntry
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="current-password"
        textContentType="password"
        maxLength={SIGN_IN_PASSWORD_MAX}
        editable={!busy}
      />
      <TextField
        label="New password"
        value={password}
        onChangeText={setPassword}
        error={errors.password}
        secureTextEntry
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="new-password"
        textContentType="newPassword"
        passwordRules={`minlength: ${PASSWORD_MIN}; maxlength: ${PASSWORD_MAX};`}
        maxLength={PASSWORD_MAX * 2}
        editable={!busy}
      />
      <TextField
        label="Repeat new password"
        value={confirm}
        onChangeText={setConfirm}
        error={errors.confirm}
        secureTextEntry
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="new-password"
        textContentType="newPassword"
        maxLength={PASSWORD_MAX * 2}
        onSubmitEditing={() => void submit()}
        editable={!busy}
      />
      <Button title="Change password" onPress={() => void submit()} busy={busy} />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 22, fontWeight: "700", color: colors.text },
  body: { fontSize: 15, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
