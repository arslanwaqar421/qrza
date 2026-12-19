import { Stack, useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback } from "react";
import { StyleSheet, Text, View } from "react-native";

import { canCreateGroup, listGroups } from "../../../../api/groups";
import { rememberWorkspace } from "../../../../api/profile";
import { canEditWorkspace, getWorkspace, ROLE_LABELS } from "../../../../api/workspaces";
import { useQuery } from "../../../../data/useQuery";
import { POLICY_OPTIONS } from "../../../../data/workspaceForm";
import { Button } from "../../../../ui/Button";
import { Loadable } from "../../../../ui/Loadable";
import { Row } from "../../../../ui/Row";
import { Screen } from "../../../../ui/Screen";
import { colors, space } from "../../../../ui/theme";

export default function WorkspaceHome() {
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
  const query = useQuery(loadWorkspace);
  const groupsQuery = useQuery(loadGroups);
  const workspace = query.data;
  const groups = groupsQuery.data ?? [];
  const policy = POLICY_OPTIONS.find((option) => option.value === workspace?.settlement_policy);
  const openedId = workspace?.id;

  // Once the workspace has loaded (so it is really one of the person's), it is
  // the one the app opens next time, also when coming back to it from another.
  useFocusEffect(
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
              <Text style={styles.title}>{workspace.name}</Text>
              {workspace.description ? (
                <Text style={styles.muted}>{workspace.description}</Text>
              ) : null}
              {workspace.status === "archived" ? (
                <Text style={styles.archived}>Archived: read only</Text>
              ) : null}
            </View>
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

const styles = StyleSheet.create({
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  archived: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
});
