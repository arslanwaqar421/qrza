import { Stack, useRouter } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, ActivityIndicator, Text } from "react-native";

import { resendVerification, verifyEmail } from "../api/account";
import { ApiError, messageFor, SignedOutError } from "../api/errors";
import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { pendingLinks, useLinkToken } from "../links/pendingLinks";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { makeStyles } from "../ui/theme";

type Status = "verifying" | "verified" | "invalid" | "failed";

const INVALID = "This link is invalid, has expired or was already used.";

/**
 * Opened from the link in a verification mail. The token is sent once, as
 * soon as the screen opens; it is forgotten once the API has answered it.
 */
export default function VerifyEmail() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const token = useLinkToken("verify-email");
  const invite = useLinkToken("group-invite");
  const [status, setStatus] = useState<Status>(token ? "verifying" : "invalid");
  const [notice, setNotice] = useState<string | null>(null);
  const [resent, setResent] = useState(false);
  const [busy, setBusy] = useState(false);
  // Tokens already sent from this screen, so a re-render never sends one twice.
  const sent = useRef(new Set<string>());
  const verifying = useRef(false);

  const signedIn = state.status === "signedIn";
  const unverified = signedIn && !state.user.email_verified_at && Boolean(state.user.email);

  async function verify(value: string) {
    // One request at a time: the token works once, so a second one would fail.
    if (verifying.current) return;
    verifying.current = true;
    setStatus("verifying");
    setNotice(null);
    try {
      await verifyEmail(value);
      pendingLinks.clear("verify-email", value);
      setStatus("verified");
      AccessibilityInfo.announceForAccessibility("Email verified");
      // The banner goes once the profile says so; the account may be another one.
      if (session.getState().status === "signedIn") {
        await session.refreshUser().catch(() => undefined);
      }
    } catch (error) {
      if (error instanceof ApiError && (error.code === "token_invalid" || error.status === 422)) {
        pendingLinks.clear("verify-email", value);
        setStatus("invalid");
        AccessibilityInfo.announceForAccessibility(INVALID);
        return;
      }
      // Offline, busy or rate limited: the token is kept so the person can retry.
      sent.current.delete(value);
      const message = messageFor(error);
      setNotice(message);
      setStatus("failed");
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      verifying.current = false;
    }
  }

  useEffect(() => {
    if (!token || sent.current.has(token)) return;
    sent.current.add(token);
    void verify(token);
    // Only a new token starts a verification.
  }, [token]);

  async function resend() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await resendVerification();
      setResent(true);
      AccessibilityInfo.announceForAccessibility("A new verification email is on its way.");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Verify email" }} />
      <Text style={styles.title}>Verify your email</Text>
      {status === "verifying" ? <ActivityIndicator accessibilityLabel="Verifying" /> : null}
      {status === "verified" ? (
        <Text style={styles.body} accessibilityRole="alert">
          Your email address is verified.
        </Text>
      ) : null}
      {status === "invalid" ? (
        <Text style={styles.body} accessibilityRole="alert">
          {INVALID}
          {unverified ? " You can have a new one sent." : ""}
        </Text>
      ) : null}
      <Notice message={notice} />
      {status === "failed" && token ? (
        <Button title="Try again" onPress={() => void verify(token)} />
      ) : null}
      {status === "invalid" && unverified ? (
        resent ? (
          <Text style={styles.body}>A new verification email is on its way. Check your inbox.</Text>
        ) : (
          <Button title="Send a new link" busy={busy} onPress={() => void resend()} />
        )
      ) : null}
      {status === "verified" && invite ? (
        <Button title="Back to your invitation" onPress={() => router.dismissTo("/group-invite")} />
      ) : null}
      {status !== "verifying" ? (
        <Button
          title={signedIn ? "Go to QRZA" : "Sign in"}
          variant={status === "verified" && invite ? "secondary" : "primary"}
          onPress={() => router.replace(signedIn ? "/" : "/sign-in")}
        />
      ) : null}
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
}));
