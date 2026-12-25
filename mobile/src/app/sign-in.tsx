import { Link } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text } from "react-native";

import { ApiError, messageFor } from "../api/errors";
import { googleClientId, GoogleSignInError, signInWithGoogle } from "../auth/google";
import { session } from "../auth/session";
import { EMAIL_MAX, emailError, normaliseEmail, SIGN_IN_PASSWORD_MAX } from "../auth/validation";
import { formatMoment } from "../data/dates";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { TextField } from "../ui/TextField";
import { makeStyles } from "../ui/theme";

const GOOGLE_FAILED = "Signing in with Google didn't work. Try again.";
// The API's email_not_verified means something else elsewhere (answering an invitation).
const GOOGLE_EMAIL_UNVERIFIED =
  "Google hasn't verified this email address, so it can't be used to sign in. Verify it with Google, or sign in with your password.";

function googleMessage(error: unknown): string {
  if (error instanceof GoogleSignInError) return GOOGLE_FAILED;
  if (error instanceof ApiError && error.code === "email_not_verified") {
    return GOOGLE_EMAIL_UNVERIFIED;
  }
  return messageFor(error);
}

const RETURN_EXPIRED = "That took too long. Sign in again.";

export default function SignIn() {
  const styles = useStyles();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [googleBusy, setGoogleBusy] = useState(false);
  const google = googleClientId() !== null;
  // Set at once, unlike state, so a second tap or Enter can't send twice.
  const inFlight = useRef(false);

  /**
   * Whether the person left QRZA and can come back: ask them, for a deactivated
   * account or one waiting to be deleted. The ticket lives only in this call.
   */
  function offerReturn(error: unknown): boolean {
    if (!(error instanceof ApiError)) return false;
    const { reactivationTicket, cancellation } = error;
    if (reactivationTicket !== null) {
      Alert.alert(
        "Reactivate your account?",
        "Your account is deactivated. Reactivate it to sign in.",
        [
          { text: "Cancel", style: "cancel" },
          {
            text: "Reactivate",
            onPress: () => void comeBack(() => session.reactivate(reactivationTicket)),
          },
        ],
        { cancelable: true },
      );
      return true;
    }
    if (cancellation !== null) {
      const when = cancellation.deletionAt ? ` on ${formatMoment(cancellation.deletionAt)}` : "";
      Alert.alert(
        "Keep your account?",
        `Your account will be deleted${when}. Cancel the deletion to sign in.`,
        [
          { text: "Not now", style: "cancel" },
          {
            text: "Cancel deletion",
            onPress: () => void comeBack(() => session.cancelDeletion(cancellation.ticket)),
          },
        ],
        { cancelable: true },
      );
      return true;
    }
    return false;
  }

  async function comeBack(redeem: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setNotice(null);
    setBusy(true);
    let signedIn = false;
    try {
      // The router moves to the app once the session is signed in.
      await redeem();
      signedIn = true;
    } catch (error) {
      const expired = error instanceof ApiError && error.code === "token_invalid";
      const message = expired ? RETURN_EXPIRED : messageFor(error);
      if (expired) setPassword("");
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (!signedIn) {
        inFlight.current = false;
        setBusy(false);
      }
    }
  }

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
      if (offerReturn(error)) {
        setBusy(false);
        return;
      }
      const message = messageFor(error);
      if (error instanceof ApiError && error.code === "invalid_credentials") setPassword("");
      setNotice(message);
      setBusy(false);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (!signedIn) inFlight.current = false;
    }
  }

  async function continueWithGoogle() {
    if (inFlight.current) return;
    inFlight.current = true;
    setNotice(null);
    setGoogleBusy(true);
    let signedIn = false;
    try {
      // The router moves to the app once the session is signed in.
      signedIn = (await signInWithGoogle()) === "signedIn";
    } catch (error) {
      if (offerReturn(error)) return;
      const message = googleMessage(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (!signedIn) {
        inFlight.current = false;
        setGoogleBusy(false);
      }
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
      <Button title="Sign in" onPress={submit} busy={busy} disabled={googleBusy} />
      {google ? (
        <Button
          title="Continue with Google"
          onPress={continueWithGoogle}
          busy={googleBusy}
          disabled={busy}
          variant="secondary"
        />
      ) : null}
      <Link href="/forgot-password" style={styles.link}>
        Forgot your password?
      </Link>
      <Link href="/sign-up" replace style={styles.link}>
        New to QRZA? Create an account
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
