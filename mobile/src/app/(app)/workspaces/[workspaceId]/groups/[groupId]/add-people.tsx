import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import { messageFor } from "../../../../../../api/errors";
import { canManageGroup, type Group, loadGroupWithWorkspace } from "../../../../../../api/groups";
import { DIRECTORY_SEARCH_MAX, listDirectory } from "../../../../../../api/members";
import { addParticipant, listParticipants } from "../../../../../../api/participants";
import { ROLE_LABELS, type Workspace } from "../../../../../../api/workspaces";
import { useQuery } from "../../../../../../data/useQuery";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Picture } from "../../../../../../ui/Picture";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { TextField } from "../../../../../../ui/TextField";
import { colors, space } from "../../../../../../ui/theme";

export default function AddPeople() {
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const [search, setSearch] = useState("");
  // The search sent to the API, set when the person submits it.
  const [searched, setSearched] = useState("");
  const load = useCallback(
    async (signal: AbortSignal) => {
      const { workspace, group } = await loadGroupWithWorkspace(workspaceId, groupId, signal);
      // People are listed only for someone who can add them.
      if (!canManageGroup(workspace, group)) return { workspace, group, candidates: [], searched };
      const [people, participants] = await Promise.all([
        listDirectory(workspaceId, searched, signal),
        listParticipants(workspaceId, groupId, signal),
      ]);
      const inGroup = new Set(participants.map((p) => p.user_id));
      return { workspace, group, candidates: people.filter((m) => !inGroup.has(m.id)), searched };
    },
    [workspaceId, groupId, searched],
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
          <Text style={styles.muted}>{whyNot(data.workspace, data.group)}</Text>
        ) : null}
        {data && manageable ? (
          <>
            <Text style={styles.muted}>
              Tap a workspace member to add them to {data.group.name}.
            </Text>
            <Notice message={notice} />
            <TextField
              label="Find a member"
              placeholder="Part of a name"
              value={search}
              onChangeText={setSearch}
              onSubmitEditing={() => setSearched(search.trim())}
              returnKeyType="search"
              autoCapitalize="none"
              autoCorrect={false}
              maxLength={DIRECTORY_SEARCH_MAX}
            />
            {/* The list shown is for an earlier search until the new answer comes. */}
            {query.loading && data.searched !== searched ? (
              <Text style={styles.muted} accessibilityLiveRegion="polite">
                Searching…
              </Text>
            ) : null}
            {data.candidates.length === 0 ? (
              <Text style={styles.muted}>
                {data.searched
                  ? "No one else matches that name."
                  : "Everyone in the workspace is already in this group. Invite more people to the workspace first."}
              </Text>
            ) : (
              <View style={styles.list}>
                {data.candidates.map((member) => {
                  const done = added.has(member.id);
                  return (
                    <Row
                      key={member.id}
                      leading={
                        <Picture name={member.display_name} id={member.avatar_id} kind="person" />
                      }
                      title={member.display_name}
                      subtitle={ROLE_LABELS[member.role]}
                      detail={done ? "Added" : adding === member.id ? "Adding…" : "Add"}
                      onPress={
                        done || adding !== null
                          ? undefined
                          : () => add(member.id, member.display_name)
                      }
                      accessibilityHint="Adds them to the group"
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

function whyNot(workspace: Workspace, group: Group): string {
  if (workspace.status === "archived") return "The workspace is archived, so no one can be added.";
  if (group.status === "archived") return "The group is archived, so no one can be added.";
  return "Only the group's managers can add people.";
}

const styles = StyleSheet.create({
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
});
