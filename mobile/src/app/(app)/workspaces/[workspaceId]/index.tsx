import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect } from "react";
import { StyleSheet, Text, View } from "react-native";

import { actorName } from "../../../../api/activity";
import { canReadAuditLog } from "../../../../api/audit";
import { type Dashboard, getDashboard } from "../../../../api/dashboard";
import { ApiError } from "../../../../api/errors";
import { canCreateGroup, listGroups } from "../../../../api/groups";
import { mayBeOfferedOwnership } from "../../../../api/ownershipTransfers";
import { rememberWorkspace } from "../../../../api/profile";
import { sharedGroupsIn } from "../../../../api/sharedGroups";
import { canEditWorkspace, getWorkspace, ROLE_LABELS } from "../../../../api/workspaces";
import { useSession } from "../../../../auth/useSession";
import { formatMoment } from "../../../../data/dates";
import { direction, formatAmount, magnitude } from "../../../../data/money";
import { useQuery } from "../../../../data/useQuery";
import { POLICY_OPTIONS } from "../../../../data/workspaceForm";
import { useScreenFocus } from "../../../../data/useScreenFocus";
import { Button } from "../../../../ui/Button";
import { Loadable } from "../../../../ui/Loadable";
import { OwnershipOfferCard } from "../../../../ui/OwnershipOfferCard";
import { Picture } from "../../../../ui/Picture";
import { Row } from "../../../../ui/Row";
import { Screen } from "../../../../ui/Screen";
import { makeStyles, space } from "../../../../ui/theme";

export default function WorkspaceHome() {
  const styles = useStyles();
  const router = useRouter();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const loadWorkspace = useCallback(
    (signal: AbortSignal) => getWorkspace(workspaceId, signal),
    [workspaceId],
  );
  // Groups load on their own, so a failure there leaves the rest of the screen usable.
  const loadGroups = useCallback(
    (signal: AbortSignal) => listGroups(workspaceId, signal),
    [workspaceId],
  );
  const loadDashboard = useCallback(
    (signal: AbortSignal) => getDashboard(workspaceId, signal),
    [workspaceId],
  );
  const query = useQuery(loadWorkspace);
  const groupsQuery = useQuery(loadGroups);
  const dashboardQuery = useQuery(loadDashboard);
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const dashboard = dashboardQuery.data;
  const workspace = query.data;
  const groups = groupsQuery.data ?? [];
  const policy = POLICY_OPTIONS.find((option) => option.value === workspace?.settlement_policy);
  const openedId = workspace?.id;

  // A guest has no workspace to open here, only the group they are in: a
  // notification that names just the workspace takes them there.
  const missing = query.error instanceof ApiError && query.error.status === 404;
  useEffect(() => {
    if (!missing) return;
    const controller = new AbortController();
    sharedGroupsIn(workspaceId, controller.signal)
      .then(([shared]) => {
        if (!shared || controller.signal.aborted) return;
        router.replace({
          pathname: "/workspaces/[workspaceId]/groups/[groupId]",
          params: { workspaceId, groupId: shared.group_id },
        });
      })
      // The screen already says the workspace couldn't be opened.
      .catch(() => undefined);
    return () => controller.abort();
  }, [missing, router, workspaceId]);

  // Once the workspace has loaded (so it is really one of the person's), it is
  // the one the app opens next time, also when coming back to it from another.
  useScreenFocus(
    useCallback(() => {
      if (openedId) void rememberWorkspace(openedId).catch(() => undefined);
    }, [openedId]),
  );

  return (
    <Screen>
      <Stack.Screen options={{ title: workspace?.name ?? "Workspace" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={workspace !== undefined}
        onRetry={query.reload}
      >
        {workspace ? (
          <>
            <View style={styles.header}>
              <View style={styles.name}>
                <Picture name={workspace.name} id={workspace.logo_id} kind="workspace" size={48} />
                <Text style={styles.title}>{workspace.name}</Text>
              </View>
              {workspace.description ? (
                <Text style={styles.muted}>{workspace.description}</Text>
              ) : null}
              {workspace.status === "archived" ? (
                <Text style={styles.archived}>Archived: read only</Text>
              ) : null}
            </View>
            {mayBeOfferedOwnership(workspace) ? (
              <OwnershipOfferCard
                key={workspace.id}
                workspace={workspace}
                myId={myId}
                onAccepted={() => {
                  // The new role changes what the screen shows and offers.
                  query.reload();
                  dashboardQuery.reload();
                  groupsQuery.reload();
                }}
              />
            ) : null}
            <Loadable
              loading={dashboardQuery.loading}
              error={dashboardQuery.error}
              hasData={dashboard !== undefined}
              onRetry={dashboardQuery.reload}
            >
              {dashboard ? <Totals dashboard={dashboard} /> : null}
            </Loadable>
            <Button
              title="Settle up"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/settle",
                  params: { workspaceId: workspace.id },
                })
              }
            />
            <Button
              title="Reports"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/reports",
                  params: { workspaceId: workspace.id },
                })
              }
            />
            <Text style={styles.heading} accessibilityRole="header">Groups</Text>
            <Loadable
              loading={groupsQuery.loading}
              error={groupsQuery.error}
              hasData={groupsQuery.data !== undefined}
              onRetry={groupsQuery.reload}
            >
              {groups.length === 0 ? (
                <Text style={styles.muted}>
                  {canCreateGroup(workspace)
                    ? "No groups yet. Start one for a trip, a flat or a shared bill."
                    : "You're not in any groups here yet."}
                </Text>
              ) : (
                <View style={styles.list}>
                  {groups.map((group) => (
                    <Row
                      key={group.id}
                      leading={<Picture name={group.name} id={group.image_id} kind="group" />}
                      title={group.name}
                      subtitle={group.description ?? undefined}
                      detail={group.status === "archived" ? "Archived" : undefined}
                      onPress={() =>
                        router.push({
                          pathname: "/workspaces/[workspaceId]/groups/[groupId]",
                          params: { workspaceId: workspace.id, groupId: group.id },
                        })
                      }
                    />
                  ))}
                </View>
              )}
            </Loadable>
            {canCreateGroup(workspace) ? (
              <Button
                title="New group"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/groups/new",
                    params: { workspaceId: workspace.id },
                  })
                }
              />
            ) : null}
            {dashboard ? (
              <>
                <Text style={styles.heading} accessibilityRole="header">
                  Recent activity
                </Text>
                {dashboard.recent_activity.length === 0 ? (
                  <Text style={styles.muted}>Nothing has happened in your groups yet.</Text>
                ) : (
                  <View style={styles.list}>
                    {dashboard.recent_activity.map((item) => (
                      <View key={item.id} style={styles.item} accessible>
                        <Text style={styles.summary}>{item.summary}</Text>
                        <Text style={styles.meta}>
                          {`${actorName(item, myId)} · ${formatMoment(item.created_at)}`}
                        </Text>
                      </View>
                    ))}
                  </View>
                )}
              </>
            ) : null}
            <Text style={styles.heading} accessibilityRole="header">Workspace</Text>
            <View style={styles.list}>
              <Row title="Your role" detail={ROLE_LABELS[workspace.role]} />
              <Row title="Currency" detail={workspace.base_currency} />
              <Row title="Payments" detail={policy?.label} />
            </View>
            <Button
              title="Members"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/members",
                  params: { workspaceId: workspace.id },
                })
              }
            />
            {canReadAuditLog(workspace) ? (
              <Button
                title="Audit log"
                variant="secondary"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/audit",
                    params: { workspaceId: workspace.id },
                  })
                }
              />
            ) : null}
            {canEditWorkspace(workspace) ? (
              <Button
                title="Workspace settings"
                variant="secondary"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/settings",
                    params: { workspaceId: workspace.id },
                  })
                }
              />
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

function netText(net: string, currency: string): string {
  const way = direction(net);
  if (way === "unknown") return "Balance unavailable";
  if (way === "settled") return "All square";
  const amount = formatAmount(magnitude(net), currency);
  return way === "owed" ? `You get back ${amount}` : `You owe ${amount}`;
}

function plural(count: number, one: string, many: string): string {
  return count === 1 ? one : `${count} ${many}`;
}

/** What you're owed and owe across your groups, and payments waiting on a confirmation. */
function Totals({ dashboard }: { dashboard: Dashboard }) {
  const styles = useStyles();
  const { currency, outstanding, pending_to_confirm, pending_awaiting } = dashboard;
  return (
    <View style={styles.list}>
      <Text style={styles.net} accessibilityRole="summary">
        {netText(outstanding.net, currency)}
      </Text>
      <Row title="Owed to you" detail={formatAmount(outstanding.owed_to_me, currency)} />
      <Row title="You owe" detail={formatAmount(outstanding.i_owe, currency)} />
      {pending_to_confirm > 0 ? (
        <Text style={styles.attention}>
          {`${plural(pending_to_confirm, "1 payment waits", "payments wait")} for you to confirm. Open Settle up to answer.`}
        </Text>
      ) : null}
      {pending_awaiting > 0 ? (
        <Text style={styles.muted}>
          {`${plural(pending_awaiting, "1 of your payments waits", "of your payments wait")} for the recipient to confirm.`}
        </Text>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { gap: space.xs },
  name: { flexDirection: "row", alignItems: "center", gap: 12 },
  title: { flex: 1, fontSize: 24, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  archived: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
  net: { fontSize: 20, fontWeight: "600", color: colors.text },
  attention: { fontSize: 15, color: colors.text, fontWeight: "600" },
  item: {
    gap: 2,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  summary: { fontSize: 15, color: colors.text },
  meta: { fontSize: 13, color: colors.muted },
}));
