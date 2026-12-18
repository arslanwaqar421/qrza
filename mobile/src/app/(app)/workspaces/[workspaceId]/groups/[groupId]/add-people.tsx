import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import { messageFor } from "../../../../../../api/errors";
import { canManageGroup, loadGroupWithWorkspace } from "../../../../../../api/groups";
import { listMembers } from "../../../../../../api/members";
import { addParticipant, listParticipants } from "../../../../../../api/participants";
import { ROLE_LABELS } from "../../../../../../api/workspaces";
import { useQuery } from "../../../../../../data/useQuery";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { colors, space } from "../../../../../../ui/theme";

export default function AddPeople() {
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [{ workspace, group }, members, participants] = await Promise.all([
        loadGroupWithWorkspace(workspaceId, groupId, signal),
        listMembers(workspaceId, signal),
        listParticipants(workspaceId, groupId, signal),
      ]);
      const inGroup = new Set(participants.map((p) => p.user_id));
      return { workspace, group, candidates: members.filter((m) => !inGroup.has(m.id)) };
    },
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const [added, setAdded] = useState<Set<string>>(() => new Set());
  const [adding, setAdding] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function add(userId: string, name: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    setAdding(userId);
    setNotice(null);
    try {
      await addParticipant(workspaceId, groupId, userId);
      setAdded((current) => new Set(current).add(userId));
      AccessibilityInfo.announceForAccessibility(`${name} added`);
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setAdding(null);
    }
  }

  const data = query.data;
  const manageable = !!data && canManageGroup(data.workspace, data.group);

  return (
    <Screen>
      <Stack.Screen options={{ title: "Add people" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        {data && !manageable ? (
          <Text style={styles.muted}>{"Only the group's managers can add people."}</Text>
        ) : null}
        {data && manageable ? (
          <>
            <Text style={styles.muted}>
              Tap a workspace member to add them to {data.group.name}.
            </Text>
            <Notice message={notice} />
            {data.candidates.length === 0 ? (
              <Text style={styles.muted}>
                Everyone in the workspace is already in this group. Invite more people to the
                workspace first.
              </Text>
            ) : (
              <View style={styles.list}>
                {data.candidates.map((member) => {
                  const done = added.has(member.id);
                  return (
                    <Row
                      key={member.id}
                      title={member.display_name}
                      subtitle={ROLE_LABELS[member.role]}
                      detail={done ? "Added" : adding === member.id ? "Adding…" : "Add"}
                      onPress={
                        done || adding !== null
                          ? undefined
                          : () => add(member.id, member.display_name)
                      }
                    />
                  );
                })}
              </View>
            )}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
});
