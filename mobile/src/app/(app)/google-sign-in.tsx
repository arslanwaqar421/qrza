import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { type Identity, getIdentities, linkGoogle, unlinkGoogle } from "../../api/identities";
import { ApiError, messageFor, SignedOutError } from "../../api/errors";
import { type GoogleCredential, GoogleSignInError, googleClientId, requestGoogleCredential } from "../../auth/google";
import { formatMoment } from "../../data/dates";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { ConfirmPassword } from "../../ui/ConfirmPassword";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { makeStyles, radius, space } from "../../ui/theme";

const LINK_FAILED = "Linking Google didn't work. Try again.";
const NOT_AVAILABLE = "Linking Google isn't available in this version of the app.";
const NO_PASSWORD =
  'Google is your only way to sign in, so it can\'t be unlinked yet. Use "Forgot your password?" on the sign-in screen to set a password first.';

type Action = "link" | "unlink";

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

/** Show whether Google is linked to this account, and link or unlink it. */
export default function GoogleSignIn() {
  const styles = useStyles();
  const query = useQuery(getIdentities);
  const [notice, setNotice] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState<Action | null>(null);
  const [busy, setBusy] = useState<Action | null>(null);
  const inFlight = useRef(false);
  // Kept in memory only, so a link retried after the password step doesn't
  // open Google (and spend a nonce) twice. Never logged or put in a route.
  const credential = useRef<GoogleCredential | null>(null);

  const google: Identity | undefined = query.data?.items.find((i) => i.provider === "google");
  const hasPassword = query.data?.has_password ?? true;
  const clientId = googleClientId();

  async function run(action: Action, afterPassword = false) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(action);
    setNotice(null);
    try {
      if (action === "link") {
        if (credential.current === null) {
          const got = await requestGoogleCredential();
          if (got === "cancelled") return;
          credential.current = got;
        }
        await linkGoogle(credential.current.idToken, credential.current.nonce);
      } else {
        await unlinkGoogle();
      }
      credential.current = null;
      setNeedsPassword(null);
      query.reload();
      const done = action === "link" ? "Google linked." : "Google unlinked.";
      setNotice(done);
      announce(done);
    } catch (error) {
      if (error instanceof SignedOutError) return;
      if (error instanceof ApiError && error.code === "reauthentication_required" && !afterPassword) {
        setNeedsPassword(action);
        return;
      }
      // The ID token and nonce are single use: a failed link starts over.
      credential.current = null;
      setNeedsPassword(null);
      let message = messageFor(error);
      if (error instanceof GoogleSignInError || (error instanceof ApiError && error.code === "oauth_failed")) {
        message = LINK_FAILED;
      }
      if (
        error instanceof ApiError &&
        (error.code === "identity_not_found" || error.code === "provider_already_linked")
      ) {
        query.reload();
      }
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirmUnlink() {
    Alert.alert("Unlink Google?", "You won't be able to sign in with Google until you link it again.", [
      { text: "Cancel", style: "cancel" },
      { text: "Unlink Google", style: "destructive", onPress: () => void run("unlink") },
    ]);
  }

  function cancelPassword() {
    credential.current = null;
    setNeedsPassword(null);
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Google sign-in" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {needsPassword !== null ? (
          <ConfirmPassword
            message={`For your security, confirm your password to ${needsPassword === "link" ? "link" : "unlink"} Google.`}
            unavailableMessage="Sign out and sign in again to change your Google sign-in."
            onConfirmed={() => run(needsPassword, true)}
            onCancel={cancelPassword}
          />
        ) : (
          <View style={styles.box}>
            <Notice message={notice} />
            {google ? (
              <>
                <View style={styles.card}>
                  <Text style={styles.title}>Google is linked</Text>
                  {google.provider_email ? <Text style={styles.body}>{google.provider_email}</Text> : null}
                  <Text style={styles.muted}>
                    {`Linked on ${formatMoment(google.linked_at)}`}
                  </Text>
                </View>
                {hasPassword ? null : <Text style={styles.muted}>{NO_PASSWORD}</Text>}
                <Button
                  title="Unlink Google"
                  variant="danger"
                  onPress={confirmUnlink}
                  busy={busy === "unlink"}
                  disabled={!hasPassword || busy !== null}
                />
              </>
            ) : (
              <>
                <Text style={styles.body}>{"Google isn't linked to your account."}</Text>
                {clientId === null ? (
                  <Text style={styles.muted}>{NOT_AVAILABLE}</Text>
                ) : (
                  <Button
                    title="Link Google"
                    onPress={() => void run("link")}
                    busy={busy === "link"}
                    disabled={busy !== null}
                  />
                )}
              </>
            )}
          </View>
        )}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: space.md },
  card: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
  title: { fontSize: 18, fontWeight: "600", color: colors.text },
  body: { fontSize: 15, color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
}));
