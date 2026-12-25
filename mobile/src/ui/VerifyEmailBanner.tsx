import { useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { resendVerification } from "../api/account";
import { messageFor, SignedOutError } from "../api/errors";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { makeStyles, radius, space } from "./theme";

/**
 * Shown to someone whose email isn't verified yet, with a way to have the
 * verification mail sent again. `purpose` says what verifying unlocks, when
 * a step was just refused for it.
 */
export function VerifyEmailBanner({ email, purpose }: { email: string; purpose?: string }) {
  const styles = useStyles();
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  async function resend() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await resendVerification();
      setSent(true);
      AccessibilityInfo.announceForAccessibility("Verification email sent");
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
    <View style={styles.banner} accessibilityRole="summary">
      <Text style={styles.title}>Verify your email</Text>
      <Text style={styles.body}>
        {sent
          ? `A new link is on its way to ${email}. Open it on this phone.`
          : purpose
            ? `Verify your email to ${purpose}. We sent a link to ${email}; open it, then try again.`
            : `We sent a link to ${email}. Verify it to answer invitations by email and keep your account safe.`}
      </Text>
      <Notice message={notice} />
      {sent ? null : (
        <Button
          title="Resend verification email"
          variant="secondary"
          busy={busy}
          onPress={() => void resend()}
        />
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  banner: {
    gap: space.xs,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.primary,
    backgroundColor: colors.surface,
  },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  body: { fontSize: 14, color: colors.text },
}));
