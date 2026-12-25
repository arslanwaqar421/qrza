import { useRouter } from "expo-router";
import { useState } from "react";
import { Alert, Text, View } from "react-native";

import { deactivateAccount } from "../../../api/account";
import { ApiError, messageFor, SignedOutError } from "../../../api/errors";
import { session } from "../../../auth/session";
import { useSession } from "../../../auth/useSession";
import { Heading } from "../../../ui/Heading";
import type { IconName } from "../../../ui/Icon";
import { Notice } from "../../../ui/Notice";
import { Picture } from "../../../ui/Picture";
import { Row } from "../../../ui/Row";
import { Screen } from "../../../ui/Screen";
import { makeStyles, space, useColors } from "../../../ui/theme";

const OPEN_BALANCES =
  "You still have open balances. Settle them first, then deactivate your account.";
const EVERYWHERE_FAILED = "Couldn't sign out your other devices. Check your connection and try again.";

const SCREENS = [
  { title: "Edit profile", icon: "person", href: "/profile" },
  { title: "Payment accounts", icon: "wallet", href: "/payment-accounts" },
  { title: "Notification settings", icon: "bell", href: "/notification-preferences" },
  { title: "Change password", icon: "lock", href: "/change-password" },
  { title: "Google sign-in", icon: "link", href: "/google-sign-in" },
  { title: "Signed-in devices", icon: "phone", href: "/devices" },
] as const satisfies readonly { title: string; icon: IconName; href: string }[];

export default function Account() {
  const styles = useStyles();
  const colors = useColors();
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
      <View style={styles.who}>
        <Picture
          name={user.display_name}
          id={user.avatar_id}
          kind="person"
          size={64}
          tone={colors.people[0]}
        />
        <View style={styles.names}>
          <Text style={styles.name}>{user.display_name}</Text>
          {user.email ? <Text style={styles.muted}>{user.email}</Text> : null}
        </View>
      </View>
      <Notice message={notice} />
      <View>
        {SCREENS.map(({ title, icon, href }) => (
          <Row
            key={title}
            title={title}
            icon={icon}
            disabled={busy !== null}
            onPress={() => router.push(href)}
          />
        ))}
      </View>
      <View>
        <Row
          title="Sign out"
          icon="leave"
          acts
          busy={busy === "signOut"}
          disabled={busy !== null}
          onPress={() => {
            setBusy("signOut");
            void session.signOut();
          }}
        />
        <Row
          title="Sign out everywhere"
          icon="leave"
          acts
          danger
          busy={busy === "everywhere"}
          disabled={busy !== null}
          onPress={confirmEverywhere}
        />
        <Row
          title="Deactivate account"
          icon="pause"
          acts
          danger
          busy={busy === "deactivate"}
          disabled={busy !== null}
          onPress={confirmDeactivate}
        />
        <Row
          title="Delete account"
          icon="trash"
          danger
          disabled={busy !== null}
          onPress={() => router.push("/delete-account")}
        />
      </View>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  who: { flexDirection: "row", alignItems: "center", gap: space.md },
  names: { flex: 1, gap: 2 },
  name: { fontSize: 20, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
