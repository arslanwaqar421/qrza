import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { messageFor } from "../../../../../api/errors";
import {
  canInvite,
  grantableRoles,
  type Invitation,
  INVITATION_STATUS_LABELS,
  listInvitations,
  revokeInvitation,
} from "../../../../../api/members";
import { getWorkspace, ROLE_LABELS } from "../../../../../api/workspaces";
import { formatMoment } from "../../../../../data/dates";
import { useQuery } from "../../../../../data/useQuery";
import { Button } from "../../../../../ui/Button";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Row } from "../../../../../ui/Row";
import { Screen } from "../../../../../ui/Screen";
import { makeStyles } from "../../../../../ui/theme";

function describe(invitation: Invitation): string {
  const parts = [ROLE_LABELS[invitation.role], INVITATION_STATUS_LABELS[invitation.status]];
  if (invitation.status === "pending") {
    parts.push(`until ${formatMoment(invitation.expires_at)}`);
  }
  if (invitation.kind === "link" && invitation.use_count > 0) {
    parts.push(`used ${invitation.use_count}×`);
  }
  return parts.join(" · ");
}

export default function Invitations() {
  const styles = useStyles();
  const router = useRouter();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, invitations] = await Promise.all([
        getWorkspace(workspaceId, signal),
        listInvitations(workspaceId, signal),
      ]);
      return { workspace, invitations };
    },
    [workspaceId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const [notice, setNotice] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const inFlight = useRef(false);

  function confirmRevoke(invitation: Invitation) {
    if (!workspace) return;
    Alert.alert(
      "Revoke this invitation?",
      "Its code stops working. People who already joined stay members.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Revoke",
          style: "destructive",
          onPress: async () => {
            if (inFlight.current) return;
            inFlight.current = true;
            setRevoking(invitation.id);
            setNotice(null);
            try {
              await revokeInvitation(workspace.id, invitation.id);
              query.reload();
            } catch (error) {
              const message = messageFor(error);
              setNotice(message);
              AccessibilityInfo.announceForAccessibility(message);
            } finally {
              inFlight.current = false;
              setRevoking(null);
            }
          },
        },
      ],
    );
  }

  const invitations = query.data?.invitations ?? [];

  return (
    <Screen>
      <Stack.Screen options={{ title: "Invitations" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {workspace ? (
          <>
            <Notice message={notice} />
            {invitations.length === 0 ? (
              <Text style={styles.muted}>No invitations yet.</Text>
            ) : (
              <View>
                {invitations.map((invitation) => (
                  <Row
                    key={invitation.id}
                    title={invitation.email ?? "Invitation code"}
                    subtitle={describe(invitation)}
                    detail={revoking === invitation.id ? "Revoking…" : undefined}
                    acts
                    onPress={
                      invitation.status === "pending" &&
                      canInvite(workspace) &&
                      grantableRoles(workspace.role).includes(invitation.role) &&
                      !revoking
                        ? () => confirmRevoke(invitation)
                        : undefined
                    }
                  />
                ))}
              </View>
            )}
            {canInvite(workspace) ? (
              <>
                <Text style={styles.muted}>Tap a waiting invitation to revoke it.</Text>
                <Button
                  title="New invitation"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/invitations/new",
                      params: { workspaceId: workspace.id },
                    })
                  }
                />
              </>
            ) : (
              <Text style={styles.muted}>{"This workspace isn't taking new members."}</Text>
            )}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
