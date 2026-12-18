import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback } from "react";
import { StyleSheet, Text, View } from "react-native";

import { canManageGroup, getGroup } from "../../../../../../api/groups";
import { getWorkspace } from "../../../../../../api/workspaces";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { colors, space } from "../../../../../../ui/theme";

export default function GroupHome() {
  const router = useRouter();
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, group] = await Promise.all([
        getWorkspace(workspaceId, signal),
        getGroup(workspaceId, groupId, signal),
      ]);
      return { workspace, group };
    },
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const group = query.data?.group;

  return (
    <Screen>
      <Stack.Screen options={{ title: group?.name ?? "Group" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {workspace && group ? (
          <>
            <View style={styles.header}>
              <Text style={styles.title}>{group.name}</Text>
              {group.description ? <Text style={styles.muted}>{group.description}</Text> : null}
              {group.status === "archived" ? (
                <Text style={styles.archived}>Archived: read only</Text>
              ) : null}
            </View>
            <View style={styles.list}>
              <Row title="Workspace" detail={workspace.name} />
              <Row title="Currency" detail={workspace.base_currency} />
              {group.is_manager ? <Row title="You manage this group" /> : null}
            </View>
            {canManageGroup(workspace, group) ? (
              <Button
                title="Group settings"
                variant="secondary"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/groups/[groupId]/settings",
                    params: { workspaceId: workspace.id, groupId: group.id },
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
  archived: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
});
