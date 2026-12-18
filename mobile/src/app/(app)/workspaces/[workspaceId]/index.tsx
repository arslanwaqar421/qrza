import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback } from "react";
import { StyleSheet, Text, View } from "react-native";

import {
  canEditWorkspace,
  getWorkspace,
  ROLE_LABELS,
} from "../../../../api/workspaces";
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
  const load = useCallback((signal: AbortSignal) => getWorkspace(workspaceId, signal), [workspaceId]);
  const query = useQuery(load);
  const workspace = query.data;
  const policy = POLICY_OPTIONS.find((option) => option.value === workspace?.settlement_policy);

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
  archived: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
});
