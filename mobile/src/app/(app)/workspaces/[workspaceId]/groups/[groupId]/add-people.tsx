import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { ApiError, messageFor } from "../../../../../../api/errors";
import {
  inviteToGroup,
  type GroupInvitation,
  listPendingGroupInvitations,
  revokeGroupInvitation,
} from "../../../../../../api/groupInvitations";
import { canManageGroup, type Group, loadGroupWithWorkspace } from "../../../../../../api/groups";
import { DIRECTORY_SEARCH_MAX, listDirectory } from "../../../../../../api/members";
import { addParticipant, listParticipants } from "../../../../../../api/participants";
import { type GroupWorkspace, ROLE_LABELS } from "../../../../../../api/workspaces";
import { EMAIL_MAX, inviteeEmailError, normaliseEmail } from "../../../../../../auth/validation";
import { formatMoment } from "../../../../../../data/dates";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Picture } from "../../../../../../ui/Picture";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { TextField } from "../../../../../../ui/TextField";
import { makeStyles, space } from "../../../../../../ui/theme";

export default function AddPeople() {
  const styles = useStyles();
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
            {/* A personal workspace has nobody else in it to pick from. */}
            {data.workspace.type === "personal" ? null : (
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
                      : "Everyone in the workspace is already in this group."}
                  </Text>
                ) : (
                  <View style={styles.list}>
                    {data.candidates.map((member) => {
                      const done = added.has(member.id);
                      return (
                        <Row
                          key={member.id}
                          leading={
                            <Picture
                              name={member.display_name}
                              id={member.avatar_id}
                              kind="person"
                            />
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
            )}
            <InviteByEmail
              workspaceId={workspaceId}
              groupId={groupId}
              groupName={data.group.name}
            />
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

/** The shared wording for this refusal speaks to the invitee; here the manager reads it. */
const ALREADY_MEMBER =
  "That person is already in this workspace. Add them from the list above instead.";

/**
 * Bring in someone who isn't in the workspace. They get this group and nothing
 * else, so it works from a personal workspace too.
 */
function InviteByEmail({
  workspaceId,
  groupId,
  groupName,
}: {
  workspaceId: string;
  groupId: string;
  groupName: string;
}) {
  const styles = useStyles();
  const load = useCallback(
    (signal: AbortSignal) => listPendingGroupInvitations(workspaceId, groupId, signal),
    [workspaceId, groupId],
  );
  const pending = useQuery(load);
  const [email, setEmail] = useState("");
  const [problem, setProblem] = useState<string | undefined>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function run(kind: string, action: () => Promise<string>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    setSentTo(null);
    try {
      AccessibilityInfo.announceForAccessibility(await action());
    } catch (error) {
      const message =
        error instanceof ApiError && error.code === "already_workspace_member"
          ? ALREADY_MEMBER
          : messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
      // Also after a refusal: an invitation may have been answered meanwhile.
      pending.reload();
    }
  }

  function send() {
    const wrong = inviteeEmailError(email);
    setProblem(wrong);
    if (wrong) {
      AccessibilityInfo.announceForAccessibility(wrong);
      return;
    }
    void run("send", async () => {
      const sent = await inviteToGroup(workspaceId, groupId, normaliseEmail(email));
      setEmail("");
      setSentTo(sent.email);
      return `Invitation sent to ${sent.email}`;
    });
  }

  function confirmRevoke(invitation: GroupInvitation) {
    Alert.alert(
      "Withdraw this invitation?",
      `The link sent to ${invitation.email} stops working.`,
      [
        { text: "Keep it", style: "cancel" },
        {
          text: "Withdraw",
          style: "destructive",
          onPress: () =>
            void run(invitation.id, async () => {
              await revokeGroupInvitation(workspaceId, groupId, invitation.id);
              return "Invitation withdrawn";
            }),
        },
      ],
    );
  }

  return (
    <>
      <Text style={styles.heading} accessibilityRole="header">
        Invite by email
      </Text>
      <Text style={styles.muted}>
        {`For someone outside the workspace. They join ${groupName} only and see nothing else.`}
      </Text>
      <Notice message={notice} />
      <TextField
        label="Their email"
        value={email}
        onChangeText={(text) => {
          setEmail(text);
          if (problem) setProblem(undefined);
        }}
        error={problem}
        keyboardType="email-address"
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="off"
        maxLength={EMAIL_MAX}
        editable={busy === null}
        onSubmitEditing={send}
        returnKeyType="send"
      />
      <Button
        title="Send invitation"
        onPress={send}
        busy={busy === "send"}
        disabled={busy !== null}
      />
      {sentTo ? <Text style={styles.muted}>{`Invitation sent to ${sentTo}.`}</Text> : null}
      {pending.data && pending.data.length > 0 ? (
        <>
          <Text style={styles.heading} accessibilityRole="header">
            Waiting for an answer
          </Text>
          <View style={styles.list}>
            {pending.data.map((invitation) => (
              <Row
                key={invitation.id}
                title={invitation.email}
                subtitle={`Until ${formatMoment(invitation.expires_at)}`}
                detail={busy === invitation.id ? "Withdrawing…" : "Withdraw"}
                onPress={busy === null ? () => confirmRevoke(invitation) : undefined}
                accessibilityHint="Withdraws the invitation"
              />
            ))}
          </View>
        </>
      ) : null}
    </>
  );
}

function whyNot(workspace: GroupWorkspace, group: Group): string {
  if (workspace.status === "archived") return "The workspace is archived, so no one can be added.";
  if (group.status === "archived") return "The group is archived, so no one can be added.";
  return "Only the group's managers can add people.";
}

const useStyles = makeStyles((colors) => ({
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
}));
