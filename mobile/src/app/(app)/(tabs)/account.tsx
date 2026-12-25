import { useRouter } from "expo-router";
import { useState } from "react";
import { Alert, Text, View } from "react-native";

import { deactivateAccount } from "../../../api/account";
import { ApiError, messageFor, SignedOutError } from "../../../api/errors";
import { session } from "../../../auth/session";
import { useSession } from "../../../auth/useSession";
import { Button } from "../../../ui/Button";
import { Heading } from "../../../ui/Heading";
import { Notice } from "../../../ui/Notice";
import { Picture } from "../../../ui/Picture";
import { Screen } from "../../../ui/Screen";
import { makeStyles, radius, space } from "../../../ui/theme";

const OPEN_BALANCES =
  "You still have open balances. Settle them first, then deactivate your account.";
const EVERYWHERE_FAILED = "Couldn't sign out your other devices. Check your connection and try again.";

export default function Account() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const [busy, setBusy] = useState<"signOut" | "everywhere" | "deactivate" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  if (state.status !== "signedIn") return null;
  const { user } = state;

  async function endEverywhere() {
    setBusy("everywhere");
    setNotice(null);
    try {
      // The router leaves this screen once the session ends.
      await session.signOutEverywhere();
    } catch (error) {
      // SignedOutError: the session already ended, and the router moves on.
      if (error instanceof SignedOutError) return;
      setNotice(EVERYWHERE_FAILED);
      setBusy(null);
    }
  }

  async function deactivate() {
    setBusy("deactivate");
    setNotice(null);
    try {
      // The router leaves this screen once the session ends.
      await deactivateAccount();
    } catch (error) {
      if (error instanceof SignedOutError) return;
      setNotice(
        error instanceof ApiError && error.code === "open_balances"
          ? OPEN_BALANCES
          : messageFor(error),
      );
      setBusy(null);
    }
  }

  function confirmDeactivate() {
    Alert.alert(
      "Deactivate your account?",
      "You'll be signed out everywhere. You can come back any time by signing in again.",
      [
        { text: "Cancel", style: "cancel" },
        { text: "Deactivate", style: "destructive", onPress: () => void deactivate() },
      ],
    );
  }

  function confirmEverywhere() {
    Alert.alert(
      "Sign out everywhere?",
      "You'll be signed out on every phone and computer, including this one.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Sign out everywhere",
          style: "destructive",
          onPress: () => void endEverywhere(),
        },
      ],
    );
  }

  return (
    <Screen tab>
      <Heading>You</Heading>
      <View style={styles.card}>
        <Picture name={user.display_name} id={user.avatar_id} kind="person" size={56} />
        <View style={styles.who}>
          <Text style={styles.name}>{user.display_name}</Text>
          {user.email ? <Text style={styles.muted}>{user.email}</Text> : null}
        </View>
      </View>
      <Notice message={notice} />
      <Button
        title="Edit profile"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/profile")}
      />
      <Button
        title="Payment accounts"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/payment-accounts")}
      />
      <Button
        title="Notification settings"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/notification-preferences")}
      />
      <Button
        title="Change password"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/change-password")}
      />
      <Button
        title="Google sign-in"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/google-sign-in")}
      />
      <Button
        title="Signed-in devices"
        variant="secondary"
        disabled={busy !== null}
        onPress={() => router.push("/devices")}
      />
      <Button
        title="Sign out"
        variant="secondary"
        busy={busy === "signOut"}
        disabled={busy !== null}
        onPress={() => {
          setBusy("signOut");
          void session.signOut();
        }}
      />
      <Button
        title="Sign out everywhere"
        variant="danger"
        busy={busy === "everywhere"}
        disabled={busy !== null}
        onPress={confirmEverywhere}
      />
      <Button
        title="Deactivate account"
        variant="danger"
        busy={busy === "deactivate"}
        disabled={busy !== null}
        onPress={confirmDeactivate}
      />
      <Button
        title="Delete account"
        variant="danger"
        disabled={busy !== null}
        onPress={() => router.push("/delete-account")}
      />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    flexDirection: "row",
    alignItems: "center",
    gap: space.md,
    padding: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  who: { flex: 1, gap: space.xs },
  name: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
}));
