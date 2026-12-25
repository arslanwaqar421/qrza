import { Link, Stack, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import { messageFor, SignedOutError } from "../../api/errors";
import { unreadCount } from "../../api/notifications";
import { finishOnboarding, listMyWorkspaces, type MyWorkspace, workspaceUnread } from "../../api/profile";
import { listSharedGroups, type SharedGroup } from "../../api/sharedGroups";
import { ROLE_LABELS } from "../../api/workspaces";
import { unreadText } from "../../notifications/targets";
import { session } from "../../auth/session";
import { useSession } from "../../auth/useSession";
import { myStandingText } from "../../data/settleUp";
import { type Query, useQuery } from "../../data/useQuery";
import { useScreenFocus } from "../../data/useScreenFocus";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { Picture } from "../../ui/Picture";
import { Row } from "../../ui/Row";
import { Screen } from "../../ui/Screen";
import { colors, space } from "../../ui/theme";
import { UpdateBanner } from "../../ui/UpdateBanner";
import { VerifyEmailBanner } from "../../ui/VerifyEmailBanner";

export default function Home() {
  const router = useRouter();
  const state = useSession();
  const name = state.status === "signedIn" ? state.user.display_name : "";
  const user = state.status === "signedIn" ? state.user : null;
  const unverifiedEmail = user && !user.email_verified_at ? user.email : null;
  // A sign-in answer doesn't say whether the welcome was seen; the profile does.
  const onboardingUnknown = !!user && user.onboarding_completed_at === undefined;
  const firstRun = !!user && user.onboarding_completed_at === null;
  const workspaces = useQuery(listMyWorkspaces);
  const items = workspaces.data ?? [];
  const shared = useQuery(listSharedGroups);
  const unread = useQuery(unreadCount);
  const badge = unreadText(unread.data);

  useScreenFocus(
    useCallback(() => {
      // An email verified elsewhere (another device, the browser) drops the banner.
      if (unverifiedEmail || onboardingUnknown) void session.refreshUser().catch(() => undefined);
    }, [unverifiedEmail, onboardingUnknown]),
  );

  return (
    <Screen>
      <Stack.Screen
        options={{
          title: "QRZA",
          headerRight: () => (
            <View style={styles.headerLinks}>
              <Link
                href="/notifications"
                style={styles.headerLink}
                accessibilityLabel={badge ? `Notifications, ${badge} unread` : "Notifications"}
              >
                {badge ? `Notifications (${badge})` : "Notifications"}
              </Link>
              <Link href="/account" style={styles.headerLink}>
                Account
              </Link>
            </View>
          ),
        }}
      />
      <Text style={styles.title}>Salaam, {name}</Text>
      <UpdateBanner />
      {firstRun ? <Welcome /> : null}
      {unverifiedEmail ? <VerifyEmailBanner email={unverifiedEmail} /> : null}
      <Text style={styles.heading}>Your workspaces</Text>
      <Loadable
        loading={workspaces.loading}
        error={workspaces.error}
        hasData={workspaces.data !== undefined}
        onRetry={() => {
          workspaces.reload();
          shared.reload();
        }}
      >
        <View style={styles.list}>
          {items.length === 0 ? (
            <Text style={styles.muted}>No workspaces yet. Create one to start sharing expenses.</Text>
          ) : (
            items.map((workspace) => (
              <Row
                key={workspace.id}
                leading={<Picture name={workspace.name} id={workspace.logo_id} kind="workspace" />}
                title={workspace.name}
                subtitle={workspaceSubtitle(workspace)}
                detail={ROLE_LABELS[workspace.role]}
                accessibilityLabel={workspaceLabel(workspace)}
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]",
                    params: { workspaceId: workspace.id },
                  })
                }
              />
            ))
          )}
        </View>
      </Loadable>
      {/* When both failed, one message and one way to try again are enough. */}
      {workspaces.error && shared.error ? null : <SharedWithYou query={shared} />}
      <Button title="New workspace" onPress={() => router.push("/workspaces/new")} />
      <Button title="Join with a code" variant="secondary" onPress={() => router.push("/join")} />
    </Screen>
  );
}

function workspaceSubtitle(workspace: MyWorkspace): string {
  const parts = [workspace.status === "archived" ? "Archived" : workspace.base_currency];
  const unread = workspaceUnread(workspace);
  if (unread) parts.push(`${unread} unread`);
  if (workspace.last_active) parts.push("Last opened");
  return parts.join(" · ");
}

function workspaceLabel(workspace: MyWorkspace): string {
  return `${workspace.name}, ${ROLE_LABELS[workspace.role]}, ${workspaceSubtitle(workspace)}`;
}

/**
 * Groups the person was invited to on their own, without joining the workspace.
 * Most people have none, so nothing shows until there is one, or until reading
 * them failed, since these groups have no other way in.
 */
function SharedWithYou({ query }: { query: Query<SharedGroup[]> }) {
  const router = useRouter();
  if (!query.error && !query.data?.length) return null;
  return (
    <>
      <Text style={styles.heading}>Shared with you</Text>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        <View style={styles.list}>
          {(query.data ?? []).map((group) => {
            const archived = group.group_status === "archived" || group.workspace_status === "archived";
            const subtitle = `Shared by ${group.shared_by}${archived ? " · Archived" : ""}`;
            const standing = myStandingText(group.net, group.currency);
            return (
              <Row
                key={group.group_id}
                title={group.group_name}
                subtitle={subtitle}
                detail={standing}
                accessibilityLabel={`${group.group_name}, ${subtitle}, ${standing}`}
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/groups/[groupId]",
                    params: { workspaceId: group.workspace_id, groupId: group.group_id },
                  })
                }
              />
            );
          })}
        </View>
      </Loadable>
    </>
  );
}

/** The first-run welcome, until the person says they've seen it. */
function Welcome() {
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
      <Text style={styles.heading}>Welcome to QRZA</Text>
      <Text style={styles.body}>
        {"Create a workspace for your family, flat or office, start a group for a trip or a bill, add expenses, and QRZA keeps track of who owes whom. Settle up by bank transfer, JazzCash, Easypaisa or cash."}
      </Text>
      <Notice message={notice} />
      <Button title="Get started" onPress={() => void done()} busy={busy} />
    </View>
  );
}

const styles = StyleSheet.create({
  welcome: {
    gap: space.xs,
    padding: space.md,
    borderRadius: 8,
    backgroundColor: colors.surface,
  },
  body: { fontSize: 15, color: colors.text },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
  headerLinks: { flexDirection: "row", gap: space.xs },
  headerLink: { fontSize: 16, color: colors.primary, padding: space.xs },
});
