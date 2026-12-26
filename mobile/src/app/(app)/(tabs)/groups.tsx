import { useRouter } from "expo-router";
import { Pressable, Text, View } from "react-native";

import { getHome, type HomeGroup } from "../../../api/home";
import { listMyWorkspaces, type MyWorkspace, workspaceUnread } from "../../../api/profile";
import { ROLE_LABELS } from "../../../api/workspaces";
import { useQuery } from "../../../data/useQuery";
import { Button } from "../../../ui/Button";
import { GroupRow } from "../../../ui/GroupRow";
import { Heading } from "../../../ui/Heading";
import { Icon } from "../../../ui/Icon";
import { Loadable } from "../../../ui/Loadable";
import { Picture } from "../../../ui/Picture";
import { Screen } from "../../../ui/Screen";
import { TextButton } from "../../../ui/TextButton";
import { makeStyles, space, useColors } from "../../../ui/theme";

async function load(signal: AbortSignal) {
  const [workspaces, home] = await Promise.all([listMyWorkspaces(signal), getHome(signal)]);
  return { workspaces, groups: home.groups };
}

/** Every group, under the workspace it is in; the way to workspaces and invitations. */
export default function Groups() {
  const styles = useStyles();
  const router = useRouter();
  const query = useQuery(load);
  const { workspaces = [], groups = [] } = query.data ?? {};
  const shared = groups.filter((group) => group.role === "external");

  return (
    <Screen tab onRefresh={query.reload}>
      <Heading action={<TextButton title="New group" onPress={() => router.push("/new-group")} />}>
        Groups
      </Heading>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {query.data && workspaces.length === 0 ? (
          <Text style={styles.muted}>No workspaces yet. Create one to start sharing expenses.</Text>
        ) : null}
        {workspaces.map((workspace) => (
          <WorkspaceGroups
            key={workspace.id}
            workspace={workspace}
            groups={groups.filter(
              (group) => group.workspace_id === workspace.id && group.role !== "external",
            )}
          />
        ))}
        {shared.length > 0 ? (
          <View>
            <Text style={styles.heading} accessibilityRole="header">
              Shared with you
            </Text>
            {shared.map((group) => (
              <GroupRow key={group.group_id} group={group} />
            ))}
          </View>
        ) : null}
        <View style={styles.actions}>
          <Button
            title="Join with a code"
            variant="secondary"
            onPress={() => router.push("/join")}
          />
          <Button
            title="New workspace"
            variant="secondary"
            onPress={() => router.push("/workspaces/new")}
          />
        </View>
      </Loadable>
    </Screen>
  );
}

function subtitleOf(workspace: MyWorkspace): string {
  const parts = [ROLE_LABELS[workspace.role]];
  if (workspace.status === "archived") parts.push("Archived");
  const unread = workspaceUnread(workspace);
  if (unread) parts.push(`${unread} unread`);
  return parts.join(" · ");
}

function WorkspaceGroups({ workspace, groups }: { workspace: MyWorkspace; groups: HomeGroup[] }) {
  const styles = useStyles();
  const colors = useColors();
  const router = useRouter();
  const subtitle = subtitleOf(workspace);
  return (
    <View>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${workspace.name}, ${subtitle}`}
        accessibilityHint="Opens the workspace: its members, invitations, reports and settings"
        onPress={() =>
          router.push({
            pathname: "/workspaces/[workspaceId]",
            params: { workspaceId: workspace.id },
          })
        }
        style={({ pressed }) => [styles.workspace, pressed ? styles.pressed : null]}
      >
        <Picture name={workspace.name} id={workspace.logo_id} kind="workspace" size={34} tone={{ fill: colors.background, ink: colors.primary }} />
        <View style={styles.name}>
          <Text style={styles.workspaceName} numberOfLines={1}>
            {workspace.name}
          </Text>
          <Text style={styles.small}>{subtitle}</Text>
        </View>
        <Icon name="forward" color={colors.muted} size={20} />
      </Pressable>
      {groups.length === 0 ? (
        <Text style={styles.none}>No groups here yet.</Text>
      ) : (
        groups.map((group) => <GroupRow key={group.group_id} group={group} inWorkspace />)
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  heading: { fontSize: 20, fontWeight: "600", color: colors.text, marginTop: space.sm },
  workspace: {
    minHeight: 56,
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 16,
    backgroundColor: colors.surface,
  },
  pressed: { opacity: 0.7 },
  name: { flex: 1 },
  workspaceName: { fontSize: 16, fontWeight: "700", color: colors.text },
  small: { fontSize: 13, color: colors.muted },
  none: { fontSize: 15, color: colors.muted, paddingVertical: 12, paddingHorizontal: 12 },
  actions: { gap: space.sm, marginTop: space.sm },
}));
