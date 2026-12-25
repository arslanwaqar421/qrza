import { Stack, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, ActivityIndicator, Alert, Text, View } from "react-native";

import { resendVerification } from "../api/account";
import { AbortedError, ApiError, messageFor, SignedOutError } from "../api/errors";
import {
  acceptInvitation,
  type InvitationPreview,
  isInvitationPreview,
  previewInvitation,
  rejectInvitation,
} from "../api/members";
import { ROLE_LABELS } from "../api/workspaces";
import { session } from "../auth/session";
import { useSession } from "../auth/useSession";
import { formatMoment } from "../data/dates";
import { useScreenFocus } from "../data/useScreenFocus";
import { pendingLinks, useLinkToken } from "../links/pendingLinks";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Screen } from "../ui/Screen";
import { makeStyles, radius, space } from "../ui/theme";

const INVALID = "This invitation is no longer valid. Ask the person who invited you for a new one.";

const OTHER_ACCOUNT =
  "This invitation can't be used with this account. It may be for another email address: sign in with the one it was sent to.";

type Preview =
  | { status: "loading" }
  | { status: "ready"; data: InvitationPreview }
  | { status: "invalid" }
  | { status: "failed"; error: unknown };

/**
 * Opened from a shared workspace invitation link (or an email invitation's).
 * Anyone can see what the invitation is for; answering needs signing in (and,
 * for an email invitation, the verified email it is for). The token stays in
 * memory only, across signing in, and is forgotten once answered or refused.
 */
export default function WorkspaceInvite() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const token = useLinkToken("invite");
  const [version, setVersion] = useState(0);
  // The preview read for one token (and retry); anything else is still loading.
  const [loaded, setLoaded] = useState<{ key: string; preview: Preview } | null>(null);
  const key = `${version}:${token ?? ""}`;
  const preview: Preview = loaded?.key === key ? loaded.preview : { status: "loading" };
  const setPreview = (next: Preview) => setLoaded({ key, preview: next });
  const [notice, setNotice] = useState<string | null>(null);
  const [needsVerifying, setNeedsVerifying] = useState(false);
  // An email invitation refused while signed in: it may be for another address.
  const [otherAccount, setOtherAccount] = useState(false);
  const [resent, setResent] = useState(false);
  const [busy, setBusy] = useState<"accept" | "decline" | "resend" | null>(null);
  const [declined, setDeclined] = useState(false);
  const inFlight = useRef(false);
  const confirming = useRef(false);

  const signedIn = state.status === "signedIn";

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    const settle = (next: Preview) => setLoaded({ key: `${version}:${token}`, preview: next });
    previewInvitation(token, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        settle(isInvitationPreview(data) ? { status: "ready", data } : { status: "failed", error: null });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || error instanceof AbortedError) return;
        if (error instanceof ApiError && (error.code === "invitation_invalid" || error.status === 422)) {
          pendingLinks.clear("invite", token);
          settle({ status: "invalid" });
          return;
        }
        settle({ status: "failed", error });
      });
    return () => controller.abort();
  }, [token, version]);

  function announce(message: string) {
    AccessibilityInfo.announceForAccessibility(message);
  }

  async function answer(kind: "accept" | "decline") {
    if (inFlight.current || !token || preview.status !== "ready") return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    setOtherAccount(false);
    try {
      if (kind === "accept") {
        const workspace = await acceptInvitation(token);
        pendingLinks.clear("invite", token);
        announce(`You joined ${workspace.name}`);
        router.replace({ pathname: "/workspaces/[workspaceId]", params: { workspaceId: workspace.id } });
        return;
      }
      await rejectInvitation(token);
      pendingLinks.clear("invite", token);
      setDeclined(true);
      announce("Invitation declined");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      if (error instanceof ApiError && error.code === "invitation_invalid" && preview.data.kind === "email") {
        // The API gives the same answer when the invitation is for another
        // email address, so the token is kept for signing in with that one.
        setOtherAccount(true);
        setNotice(OTHER_ACCOUNT);
        announce(OTHER_ACCOUNT);
        return;
      }
      if (error instanceof ApiError && error.code === "invitation_invalid") {
        pendingLinks.clear("invite", token);
        setPreview({ status: "invalid" });
        announce(INVALID);
        return;
      }
      if (error instanceof ApiError && error.code === "email_unverified") setNeedsVerifying(true);
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirmDecline() {
    if (confirming.current || inFlight.current || preview.status !== "ready") return;
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    Alert.alert(
      "Decline this invitation?",
      preview.data.kind === "email"
        ? "You won't join the workspace, and this invitation can't be used again."
        : "You won't join the workspace.",
      [
        { text: "Back", style: "cancel", onPress: closed },
        {
          text: "Decline",
          style: "destructive",
          onPress: () => {
            closed();
            void answer("decline");
          },
        },
      ],
      { cancelable: true, onDismiss: closed },
    );
  }

  async function resend() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy("resend");
    try {
      await resendVerification();
      setResent(true);
      announce("A verification email is on its way.");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  // Coming back here (from sign-in, say) cancels any wish to return after sign-in.
  useScreenFocus(
    useCallback(() => {
      pendingLinks.cancelInviteResume();
    }, []),
  );

  function signInFirst(path: "/sign-in" | "/sign-up") {
    // Back here once signed in; the token itself stays in memory only.
    pendingLinks.resumeInviteAfterSignIn("invite");
    router.push(path);
  }

  async function switchAccount() {
    if (inFlight.current) return;
    setOtherAccount(false);
    setNotice(null);
    pendingLinks.resumeInviteAfterSignIn("invite");
    await session.signOut();
    router.push("/sign-in");
  }

  function notNow() {
    if (token) pendingLinks.clear("invite", token);
    router.replace(signedIn ? "/" : "/sign-in");
  }

  const title = <Stack.Screen options={{ title: "Workspace invitation" }} />;

  if (declined) {
    return (
      <Screen>
        {title}
        <Text style={styles.title}>Invitation declined</Text>
        <Button title="Go to QRZA" onPress={() => router.replace(signedIn ? "/" : "/sign-in")} />
      </Screen>
    );
  }

  if (!token || preview.status === "invalid") {
    return (
      <Screen>
        {title}
        <Text style={styles.title}>Workspace invitation</Text>
        <Text style={styles.body} accessibilityRole="alert">
          {INVALID}
        </Text>
        <Button title={signedIn ? "Go to QRZA" : "Sign in"} onPress={notNow} />
      </Screen>
    );
  }

  return (
    <Screen>
      {title}
      <Text style={styles.title}>Workspace invitation</Text>
      {preview.status === "loading" ? <ActivityIndicator accessibilityLabel="Loading" /> : null}
      {preview.status === "failed" ? (
        <View style={styles.box}>
          <Notice message={messageFor(preview.error)} />
          <Button
            title="Try again"
            variant="secondary"
            onPress={() => setVersion((value) => value + 1)}
          />
        </View>
      ) : null}
      {preview.status === "ready" ? (
        <>
          <View style={styles.card}>
            <Text style={styles.body}>
              {`${preview.data.inviter_name} invited you to join `}
              <Text style={styles.strong}>{preview.data.workspace_name}</Text>
              {` as ${ROLE_LABELS[preview.data.role]}.`}
            </Text>
            <Text style={styles.muted}>{`Answer by ${formatMoment(preview.data.expires_at)}.`}</Text>
          </View>
          <Notice message={notice} />
          {signedIn ? (
            <>
              {state.user.email ? (
                <Text style={styles.muted}>{`Signed in as ${state.user.email}`}</Text>
              ) : null}
              {needsVerifying ? (
                resent ? (
                  <Text style={styles.body}>
                    A verification email is on its way. Open its link, then come back here.
                  </Text>
                ) : (
                  <Button
                    title="Send verification email"
                    variant="secondary"
                    busy={busy === "resend"}
                    disabled={busy !== null}
                    onPress={() => void resend()}
                  />
                )
              ) : null}
              {otherAccount ? (
                <Button
                  title="Sign in with another account"
                  variant="secondary"
                  disabled={busy !== null}
                  onPress={() => void switchAccount()}
                />
              ) : null}
              <Button
                title="Join workspace"
                busy={busy === "accept"}
                disabled={busy !== null}
                onPress={() => void answer("accept")}
              />
              <Button
                title="Decline"
                variant="danger"
                busy={busy === "decline"}
                disabled={busy !== null}
                onPress={confirmDecline}
              />
            </>
          ) : (
            <>
              <Text style={styles.muted}>
                {preview.data.kind === "email"
                  ? "Sign in or create an account with the email this invitation is for. You will come back here afterwards."
                  : "Sign in or create an account to answer. You will come back here afterwards."}
              </Text>
              <Button title="Sign in to answer" onPress={() => signInFirst("/sign-in")} />
              <Button
                title="Create an account"
                variant="secondary"
                onPress={() => signInFirst("/sign-up")}
              />
            </>
          )}
          <Button title="Not now" variant="secondary" disabled={busy !== null} onPress={notNow} />
        </>
      ) : null}
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  strong: { fontWeight: "700" },
  muted: { fontSize: 15, color: colors.muted },
  box: { gap: space.xs },
  card: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
}));
