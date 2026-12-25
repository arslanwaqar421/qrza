import { useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { AccessibilityInfo, Pressable, Text, View } from "react-native";

import { messageFor, SignedOutError } from "../../../api/errors";
import { getHome, isArchived } from "../../../api/home";
import { unreadCount } from "../../../api/notifications";
import { finishOnboarding } from "../../../api/profile";
import { session } from "../../../auth/session";
import { useSession } from "../../../auth/useSession";
import { firstName } from "../../../data/names";
import { useQuery } from "../../../data/useQuery";
import { useScreenFocus } from "../../../data/useScreenFocus";
import { unreadText } from "../../../notifications/targets";
import { Button } from "../../../ui/Button";
import { GroupRow } from "../../../ui/GroupRow";
import { Icon } from "../../../ui/Icon";
import { Loadable } from "../../../ui/Loadable";
import { Notice } from "../../../ui/Notice";
import { Picture } from "../../../ui/Picture";
import { Screen } from "../../../ui/Screen";
import { TextButton } from "../../../ui/TextButton";
import { makeStyles, radius, space, useColors } from "../../../ui/theme";
import { Totals } from "../../../ui/Totals";
import { UpdateBanner } from "../../../ui/UpdateBanner";
import { VerifyEmailBanner } from "../../../ui/VerifyEmailBanner";
import { WaitingPayments } from "../../../ui/WaitingPayments";

/** Where the person stands, what waits for them, and their groups. */
export default function Home() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const user = state.status === "signedIn" ? state.user : null;
  const unverifiedEmail = user && !user.email_verified_at ? user.email : null;
  // A sign-in answer doesn't say whether the welcome was seen; the profile does.
  const onboardingUnknown = !!user && user.onboarding_completed_at === undefined;
  const firstRun = !!user && user.onboarding_completed_at === null;
  const query = useQuery(getHome);
  const unread = useQuery(unreadCount);
  const home = query.data;
  // Archived groups are settled; the Groups tab still has them.
  const groups = home?.groups.filter((group) => !isArchived(group)) ?? [];

  useScreenFocus(
    useCallback(() => {
      // An email verified elsewhere (another device, the browser) drops the banner.
      if (unverifiedEmail || onboardingUnknown) void session.refreshUser().catch(() => undefined);
    }, [unverifiedEmail, onboardingUnknown]),
  );

  function reload() {
    query.reload();
    unread.reload();
  }

  return (
    <Screen tab onRefresh={reload} refreshing={query.loading && home !== undefined}>
      <Greeting
        name={user?.display_name ?? ""}
        avatarId={user?.avatar_id}
        unread={unreadText(unread.data)}
      />
      <UpdateBanner />
      {firstRun ? <Welcome /> : null}
      {unverifiedEmail ? <VerifyEmailBanner email={unverifiedEmail} /> : null}
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={home !== undefined}
        onRetry={reload}
      >
        {home ? (
          <View style={styles.sections}>
            <Totals totals={home.totals} />
            <WaitingPayments payments={home.waiting} onConfirmed={reload} />
            <View>
              <View style={styles.line}>
                <Text style={styles.heading} accessibilityRole="header">
                  Your groups
                </Text>
                {groups.length > 0 ? (
                  <TextButton title="New group" onPress={() => router.push("/new-group")} />
                ) : null}
              </View>
              {groups.length > 0 ? (
                groups.map((group) => <GroupRow key={group.group_id} group={group} />)
              ) : (
                <View style={styles.empty}>
                  <Text style={styles.muted}>
                    No groups yet. Start one for a trip, a flat or a shared bill, or join with a
                    code someone sent you.
                  </Text>
                  <Button title="New group" onPress={() => router.push("/new-group")} />
                  <Button
                    title="Join with a code"
                    variant="secondary"
                    onPress={() => router.push("/join")}
                  />
                </View>
              )}
            </View>
          </View>
        ) : null}
      </Loadable>
    </Screen>
  );
}

function Greeting({
  name,
  avatarId,
  unread,
}: {
  name: string;
  avatarId: string | null | undefined;
  unread: string | null;
}) {
  const styles = useStyles();
  const colors = useColors();
  const router = useRouter();
  return (
    <View style={styles.greeting}>
      <Picture name={name} id={avatarId} kind="person" size={40} tone={colors.people[0]} />
      <Text style={styles.salaam} numberOfLines={1}>{`Salaam, ${firstName(name)}`}</Text>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={unread ? `Notifications, ${unread} unread` : "Notifications"}
        onPress={() => router.push("/notifications")}
        style={({ pressed }) => [styles.bell, pressed ? styles.pressed : null]}
      >
        <Icon name="bell" color={colors.text} size={22} />
        {unread ? <View style={styles.dot} /> : null}
      </Pressable>
    </View>
  );
}

/** The first-run welcome, until the person says they've seen it. */
function Welcome() {
  const styles = useStyles();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  async function done() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      // The welcome goes away once the session shows it as done.
      await finishOnboarding();
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      setBusy(false);
    }
  }

  return (
    <View style={styles.welcome} accessibilityRole="summary">
      <Text style={styles.welcomeTitle}>Welcome to QRZA</Text>
      <Text style={styles.body}>
        {"Start a group for a trip, a flat or a shared bill, add expenses, and QRZA keeps track of who owes whom. Settle up by bank transfer, JazzCash, Easypaisa or cash."}
      </Text>
      <Notice message={notice} />
      <Button title="Get started" onPress={() => void done()} busy={busy} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  greeting: { flexDirection: "row", alignItems: "center", gap: 12 },
  salaam: { flex: 1, fontSize: 17, fontWeight: "600", color: colors.text },
  bell: {
    width: 44,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 15,
    backgroundColor: colors.surface,
  },
  dot: {
    position: "absolute",
    top: 9,
    right: 9,
    width: 9,
    height: 9,
    borderRadius: 5,
    backgroundColor: colors.owe,
  },
  pressed: { opacity: 0.6 },
  sections: { gap: 24 },
  line: { minHeight: 44, flexDirection: "row", alignItems: "center", gap: 12 },
  heading: { flex: 1, fontSize: 22, fontWeight: "600", color: colors.text },
  empty: { gap: space.sm },
  muted: { fontSize: 15, color: colors.muted },
  welcome: {
    gap: space.sm,
    padding: space.md,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
  },
  welcomeTitle: { fontSize: 20, fontWeight: "600", color: colors.text },
  body: { fontSize: 15, color: colors.text },
}));
