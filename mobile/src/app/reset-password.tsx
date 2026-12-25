import { Stack, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { resetPassword } from "../api/account";
import { ApiError, failedFields, messageFor } from "../api/errors";
import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { newPasswordError, PASSWORD_MAX, PASSWORD_MIN } from "../auth/validation";
import { pendingLinks, useLinkToken } from "../links/pendingLinks";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { makeStyles } from "../ui/theme";

type Errors = { password?: string; confirm?: string };

const INVALID = "This link is invalid, has expired or was already used. Ask for a new one.";

/**
 * Opened from the link in a password reset mail: choose a new password. On
 * success the API ends every session of that account, so it is signed in again
 * with the new password.
 */
export default function ResetPassword() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const token = useLinkToken("reset-password");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const inFlight = useRef(false);

  const signedIn = state.status === "signedIn";

  async function submit() {
    if (inFlight.current || !token) return;
    const found: Errors = {
      password: newPasswordError(password),
      confirm: confirm === password ? undefined : "The passwords don't match.",
    };
    setErrors(found);
    setNotice(null);
    const firstError = found.password ?? found.confirm;
    if (firstError) {
      AccessibilityInfo.announceForAccessibility(firstError);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      await resetPassword(token, password);
      pendingLinks.clear("reset-password", token);
      setPassword("");
      setConfirm("");
      setDone(true);
      AccessibilityInfo.announceForAccessibility("Password changed");
      // If this device was signed in to that account, its session has ended:
      // finding out now sends the person to sign in.
      if (session.getState().status === "signedIn") {
        await session.refreshUser().catch(() => undefined);
      }
    } catch (error) {
      if (error instanceof ApiError && error.code === "token_invalid") {
        pendingLinks.clear("reset-password", token);
        setPassword("");
        setConfirm("");
        setInvalid(true);
        AccessibilityInfo.announceForAccessibility(INVALID);
      } else {
        const failed = failedFields(error);
        if (failed.includes("new_password")) {
          setErrors({ password: `Use ${PASSWORD_MIN} to ${PASSWORD_MAX} characters.` });
        }
        const message = messageFor(error);
        setNotice(message);
        AccessibilityInfo.announceForAccessibility(message);
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const leave = () => router.replace(signedIn ? "/" : "/sign-in");

  if (done) {
    return (
      <Screen>
        <Stack.Screen options={{ title: "Reset password" }} />
        <Text style={styles.title}>Password changed</Text>
        <Text style={styles.body} accessibilityRole="alert">
          Your password has been changed, and every device signed in to that account has been signed
          out. Sign in with your new password.
        </Text>
        <Button title={signedIn ? "Go to QRZA" : "Sign in"} onPress={leave} />
      </Screen>
    );
  }

  if (!token || invalid) {
    return (
      <Screen>
        <Stack.Screen options={{ title: "Reset password" }} />
        <Text style={styles.title}>Reset your password</Text>
        <Text style={styles.body} accessibilityRole="alert">
          {INVALID}
        </Text>
        {signedIn ? (
          <Button title="Go to QRZA" onPress={leave} />
        ) : (
          <>
            <Button title="Send a new link" onPress={() => router.replace("/forgot-password")} />
            <Button title="Sign in" variant="secondary" onPress={leave} />
          </>
        )}
      </Screen>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Reset password" }} />
      <Text style={styles.title}>Choose a new password</Text>
      <Text style={styles.muted}>
        {`Use at least ${PASSWORD_MIN} characters. Every device signed in to your account will be signed out.`}
      </Text>
      <Notice message={notice} />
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
        onSubmitEditing={submit}
      />
      <Button title="Change password" onPress={submit} busy={busy} />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
