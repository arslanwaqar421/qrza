import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { messageFor } from "../../../../../api/errors";
import {
  canInvite,
  canLeave,
  canManageMember,
  leaveWorkspace,
  listMembers,
} from "../../../../../api/members";
import { getWorkspace, ROLE_LABELS } from "../../../../../api/workspaces";
import { useSession } from "../../../../../auth/useSession";
import { useQuery } from "../../../../../data/useQuery";
import { Button } from "../../../../../ui/Button";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Picture } from "../../../../../ui/Picture";
import { Row } from "../../../../../ui/Row";
import { Screen } from "../../../../../ui/Screen";
import { makeStyles, space, useColors } from "../../../../../ui/theme";

export default function Members() {
  const styles = useStyles();
  const colors = useColors();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, members] = await Promise.all([
        getWorkspace(workspaceId, signal),
        listMembers(workspaceId, signal),
      ]);
      return { workspace, members };
    },
    [workspaceId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const [notice, setNotice] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const inFlight = useRef(false);

  function confirmLeave() {
    if (!workspace) return;
    Alert.alert(
      `Leave ${workspace.name}?`,
      "You'll lose access to its groups and expenses. Someone has to invite you again to come back.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Leave",
          style: "destructive",
          onPress: async () => {
            if (inFlight.current) return;
            inFlight.current = true;
            setLeaving(true);
            setNotice(null);
            try {
              await leaveWorkspace(workspace.id);
              router.dismissTo("/");
            } catch (error) {
              const message = messageFor(error);
              setNotice(message);
              AccessibilityInfo.announceForAccessibility(message);
              inFlight.current = false;
              setLeaving(false);
            }
          },
        },
      ],
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Members" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {workspace && query.data ? (
          <>
            <Notice message={notice} />
            <View>
              {query.data.members.map((member) => {
                const isMe = member.id === myId;
                const manageable =
                  !isMe &&
                  workspace.status === "active" &&
                  canManageMember(workspace.role, member.role);
                return (
                  <Row
                    key={member.id}
                    leading={
                      <Picture name={member.display_name} id={member.avatar_id} kind="person" tone={isMe ? colors.people[0] : undefined} />
                    }
                    title={isMe ? `${member.display_name} (you)` : member.display_name}
                    detail={ROLE_LABELS[member.role]}
                    onPress={
                      manageable
                        ? () =>
                            router.push({
                              pathname: "/workspaces/[workspaceId]/members/[userId]",
                              params: { workspaceId: workspace.id, userId: member.id },
                            })
                        : undefined
                    }
                  />
                );
              })}
            </View>
            {workspace.type === "personal" ? (
              <Text style={styles.muted}>Your personal workspace is just for you.</Text>
            ) : null}
            <View>
              {canInvite(workspace) ? (
                <Row
                  title="Invitations"
                  icon="mail"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/invitations",
                      params: { workspaceId: workspace.id },
                    })
                  }
                />
              ) : null}
              {workspace.type === "organization" && workspace.role === "owner" ? (
                <Row
                  title="Transfer ownership"
                  icon="swap"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/ownership",
                      params: { workspaceId: workspace.id },
                    })
                  }
                />
              ) : null}
            </View>
            {canLeave(workspace) ? (
              <View style={styles.danger}>
                <Button
                  title="Leave workspace"
                  variant="danger"
                  onPress={confirmLeave}
                  busy={leaving}
                  disabled={leaving}
                />
              </View>
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  danger: { marginTop: space.lg },
}));
