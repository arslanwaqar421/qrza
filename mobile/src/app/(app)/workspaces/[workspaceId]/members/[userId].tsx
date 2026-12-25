import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { messageFor } from "../../../../../api/errors";
import {
  canManageMember,
  changeMemberRole,
  type GrantableRole,
  grantableRoles,
  listMembers,
  removeMember,
} from "../../../../../api/members";
import { getWorkspace, ROLE_LABELS } from "../../../../../api/workspaces";
import { useSession } from "../../../../../auth/useSession";
import { useQuery } from "../../../../../data/useQuery";
import { Button } from "../../../../../ui/Button";
import { Choice } from "../../../../../ui/Choice";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Picture } from "../../../../../ui/Picture";
import { Screen } from "../../../../../ui/Screen";
import { makeStyles, space } from "../../../../../ui/theme";

export default function MemberScreen() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", userId = "" } = useLocalSearchParams<{
    workspaceId: string;
    userId: string;
  }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, members] = await Promise.all([
        getWorkspace(workspaceId, signal),
        listMembers(workspaceId, signal),
      ]);
      return { workspace, member: members.find((m) => m.id === userId) ?? null };
    },
    [workspaceId, userId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const member = query.data?.member;
  const manageable =
    !!workspace &&
    !!member &&
    member.id !== myId &&
    workspace.status === "active" &&
    canManageMember(workspace.role, member.role);

  const [role, setRole] = useState<GrantableRole>("member");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "remove" | null>(null);
  const inFlight = useRef(false);
  const filledFor = useRef<string | null>(null);

  useEffect(() => {
    if (!member || member.role === "owner" || filledFor.current === member.id) return;
    filledFor.current = member.id;
    setRole(member.role);
  }, [member]);

  async function run(kind: "save" | "remove", action: () => Promise<unknown>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    try {
      await action();
      router.back();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      inFlight.current = false;
      setBusy(null);
    }
  }

  function save() {
    if (!workspace || !member) return;
    if (role === member.role) {
      router.back();
      return;
    }
    void run("save", () => changeMemberRole(workspace.id, member.id, role));
  }

  function confirmRemove() {
    if (!workspace || !member) return;
    Alert.alert(
      `Remove ${member.display_name}?`,
      "They lose access to this workspace. Their past expenses stay in its groups.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Remove",
          style: "destructive",
          onPress: () => run("remove", () => removeMember(workspace.id, member.id)),
        },
      ],
    );
  }

  const options = workspace
    ? grantableRoles(workspace.role).map((value) => ({ value, label: ROLE_LABELS[value] }))
    : [];

  return (
    <Screen>
      <Stack.Screen options={{ title: member?.display_name ?? "Member" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {query.data && !member ? (
          <Text style={styles.muted}>This person is no longer a member of the workspace.</Text>
        ) : null}
        {member && !manageable ? (
          <Text style={styles.muted}>
            {`${member.display_name} is ${ROLE_LABELS[member.role]}. You can't change their role.`}
          </Text>
        ) : null}
        {member && manageable ? (
          <>
            <View style={styles.who}>
              <Picture name={member.display_name} id={member.avatar_id} kind="person" size={64} />
              <Text style={styles.title}>{member.display_name}</Text>
            </View>
            <Notice message={notice} />
            <Choice
              label="Role"
              options={options}
              value={role}
              onChange={setRole}
              disabled={busy !== null}
            />
            <Button
              title="Save role"
              onPress={save}
              busy={busy === "save"}
              disabled={busy !== null}
            />
            <View style={styles.danger}>
              <Button
                title="Remove from workspace"
                variant="danger"
                onPress={confirmRemove}
                busy={busy === "remove"}
                disabled={busy !== null}
              />
            </View>
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  who: { flexDirection: "row", alignItems: "center", gap: space.md },
  title: { flex: 1, fontSize: 22, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  danger: { marginTop: space.lg },
}));
