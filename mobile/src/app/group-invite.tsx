import { Stack, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, ActivityIndicator, Alert, Text, View } from "react-native";

import { resendVerification } from "../api/account";
import { AbortedError, ApiError, messageFor, SignedOutError } from "../api/errors";
import {
  acceptGroupInvitation,
  type GroupInvitationPreview,
  isPreview,
  type JoinedGroup,
  previewGroupInvitation,
  rejectGroupInvitation,
} from "../api/groupInvitations";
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

type Preview =
  | { status: "loading" }
  | { status: "ready"; data: GroupInvitationPreview }
  | { status: "invalid" }
  | { status: "failed"; error: unknown };

type Outcome =
  | { kind: "joined"; groupName: string; group: JoinedGroup }
 | { kind: "declined" }
  | null;

/** The account answering isn't the one the invitation was sent to. */
const WRONG_ACCOUNT = "invitation_email_mismatch";

/**
 * Opened from the link in a group invitation mail. Anyone can see what the
 * invitation is for; answering needs signing in with the verified email it was
 * sent to. The token stays in memory only, across signing in, and is
 * forgotten once answered or refused.
 */
export default function GroupInvite() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const token = useLinkToken("group-invite");
  const [version, setVersion] = useState(0);
  // The preview read for one token (and retry); anything else is still loading.
  const [loaded, setLoaded] = useState<{ key: string; preview: Preview } | null>(null);
  const key = `${version}:${token ?? ""}`;
  const preview: Preview = loaded?.key === key ? loaded.preview : { status: "loading" };
  const setPreview = (next: Preview) => setLoaded({ key, preview: next });
  const [notice, setNotice] = useState<string | null>(null);
  const [needsVerifying, setNeedsVerifying] = useState(false);
  const [wrongAccount, setWrongAccount] = useState(false);
  const [resent, setResent] = useState(false);
  const [busy, setBusy] = useState<"accept" | "decline" | "resend" | null>(null);
  const [outcome, setOutcome] = useState<Outcome>(null);
  const inFlight = useRef(false);
  const confirming = useRef(false);

  const signedIn = state.status === "signedIn";

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    const settle = (next: Preview) => setLoaded({ key: `${version}:${token}`, preview: next });
    previewGroupInvitation(token, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        settle(isPreview(data) ? { status: "ready", data } : { status: "failed", error: null });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || error instanceof AbortedError) return;
        if (error instanceof ApiError && (error.code === "invitation_invalid" || error.status === 422)) {
          pendingLinks.clear("group-invite", token);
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
    setNeedsVerifying(false);
    try {
      if (kind === "accept") {
        const group = await acceptGroupInvitation(token);
        setOutcome({ kind: "joined", groupName: preview.data.group_name, group });
        announce(`You joined ${preview.data.group_name}`);
      } else {
        await rejectGroupInvitation(token);
        setOutcome({ kind: "declined" });
        announce("Invitation declined");
      }
      pendingLinks.clear("group-invite", token);
    } catch (error) {
      if (error instanceof SignedOutError) return;
      if (error instanceof ApiError && error.code === "invitation_invalid") {
        pendingLinks.clear("group-invite", token);
        setPreview({ status: "invalid" });
        announce(INVALID);
        return;
      }
      if (error instanceof ApiError && error.code === "email_not_verified") {
        setNeedsVerifying(true);
      }
      setWrongAccount(error instanceof ApiError && error.code === WRONG_ACCOUNT);
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirmDecline() {
    if (confirming.current || inFlight.current) return;
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    Alert.alert(
      "Decline this invitation?",
      "You won't join the group, and this invitation can't be used again.",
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
    pendingLinks.resumeInviteAfterSignIn("group-invite");
    router.push(path);
  }

  async function switchAccount() {
    if (inFlight.current) return;
    setWrongAccount(false);
    setNotice(null);
    pendingLinks.resumeInviteAfterSignIn("group-invite");
    await session.signOut();
    router.push("/sign-in");
  }

  function notNow() {
    if (token) pendingLinks.clear("group-invite", token);
    router.replace(signedIn ? "/" : "/sign-in");
  }

  const title = <Stack.Screen options={{ title: "Group invitation" }} />;

  /** Home first, so going back from the group lands there. */
  function openGroup(group: JoinedGroup) {
    router.replace("/");
    router.push({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]",
      params: { workspaceId: group.workspace_id, groupId: group.group_id },
    });
  }

  if (outcome) {
    return (
      <Screen>
        {title}
        <Text style={styles.title}>
          {outcome.kind === "joined" ? `You joined ${outcome.groupName}` : "Invitation declined"}
        </Text>
        {outcome.kind === "joined" ? (
          <Text style={styles.body}>
            {"See what you owe, add expenses and settle up. You'll find the group on your home screen."}
          </Text>
        ) : null}
        {outcome.kind === "joined" ? (
          <Button title="Open group" onPress={() => openGroup(outcome.group)} />
        ) : (
          <Button title="Go to QRZA" onPress={() => router.replace("/")} />
        )}
      </Screen>
    );
  }

  if (!token || preview.status === "invalid") {
    return (
      <Screen>
        {title}
        <Text style={styles.title}>Group invitation</Text>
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
      <Text style={styles.title}>Group invitation</Text>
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
              <Text style={styles.strong}>{preview.data.group_name}</Text>
              {` in ${preview.data.workspace_name}.`}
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
              {wrongAccount ? (
                <Button
                  title="Sign in with another account"
                  variant="secondary"
                  disabled={busy !== null}
                  onPress={() => void switchAccount()}
                />
              ) : null}
              <Button
                title="Join group"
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
                Sign in or create an account with the email this invitation was sent to. You will
                come back here afterwards.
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
