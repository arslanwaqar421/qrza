import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { Alert, Text } from "react-native";

import { listMembers, type Member } from "../../../../api/members";
import {
  canOfferOwnership,
  cancelTransfer,
  getPendingTransfer,
  offerOwnership,
  type OwnershipTransfer,
  personName,
} from "../../../../api/ownershipTransfers";
import { getWorkspace, type Workspace } from "../../../../api/workspaces";
import { useSession } from "../../../../auth/useSession";
import { formatMoment } from "../../../../data/dates";
import { useQuery } from "../../../../data/useQuery";
import { useTransferAction } from "../../../../data/useTransferAction";
import { Button } from "../../../../ui/Button";
import { Choice } from "../../../../ui/Choice";
import { Loadable } from "../../../../ui/Loadable";
import { Notice } from "../../../../ui/Notice";
import { Screen } from "../../../../ui/Screen";
import { makeStyles } from "../../../../ui/theme";

// Not canOfferOwnership: an archived workspace's pending offer can still be cancelled.
const ownsOrganization = (workspace: Workspace) =>
  workspace.type === "organization" && workspace.role === "owner";

export default function Ownership() {
  const styles = useStyles();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const workspace = await getWorkspace(workspaceId, signal);
      if (!ownsOrganization(workspace)) return { workspace, members: [], transfer: null };
      const [members, transfer] = await Promise.all([
        listMembers(workspaceId, signal),
        getPendingTransfer(workspaceId, signal),
      ]);
      return { workspace, members, transfer };
    },
    [workspaceId],
  );
  const query = useQuery(load);
  const { busy, notice, run } = useTransferAction(query);
  const [chosenId, setChosenId] = useState("");

  function confirmOffer(workspace: Workspace, member: Member) {
    Alert.alert(
      `Offer ownership of ${workspace.name} to ${member.display_name}?`,
      "When they accept, they become the Owner and you become an Admin.",
      [
        { text: "Cancel", style: "cancel" },
        { text: "Offer", onPress: () => run(() => offerOwnership(workspace.id, member.id)) },
      ],
    );
  }

  function confirmCancel(workspace: Workspace, transfer: OwnershipTransfer) {
    Alert.alert(
      `Cancel the ownership offer to ${personName(transfer.to_user)}?`,
      `You stay the Owner of ${workspace.name}.`,
      [
        { text: "Keep offer", style: "cancel" },
        {
          text: "Cancel offer",
          style: "destructive",
          onPress: () => run(() => cancelTransfer(workspace.id, transfer.id)),
        },
      ],
    );
  }

  function content({ workspace, members, transfer }: NonNullable<typeof query.data>) {
    if (!ownsOrganization(workspace)) {
      return (
        <Text style={styles.muted}>
          Only the Owner of an organization workspace can transfer its ownership.
        </Text>
      );
    }
    if (transfer) {
      return (
        <>
          <Text style={styles.text}>
            {`You offered ownership to ${personName(transfer.to_user)}. The offer expires on ${formatMoment(transfer.expires_at)}.`}
          </Text>
          <Button
            title="Cancel offer"
            variant="danger"
            onPress={() => confirmCancel(workspace, transfer)}
            disabled={busy}
          />
        </>
      );
    }
    if (!canOfferOwnership(workspace)) {
      return (
        <Text style={styles.muted}>
          This workspace is archived, so ownership can&apos;t be offered.
        </Text>
      );
    }
    const others = members.filter((member) => member.id !== myId && member.role !== "owner");
    if (others.length === 0) {
      return (
        <Text style={styles.muted}>
          Ownership can only go to another member. Invite someone first.
        </Text>
      );
    }
    const chosen = others.find((member) => member.id === chosenId);
    return (
      <>
        <Text style={styles.muted}>
          The member you choose becomes the Owner once they accept, and you become an Admin. The
          offer lasts 7 days.
        </Text>
        <Choice
          label="New owner"
          options={others.map((member) => ({ value: member.id, label: member.display_name }))}
          value={chosenId}
          onChange={setChosenId}
          disabled={busy}
        />
        <Button
          title="Offer ownership"
          onPress={() => chosen && confirmOffer(workspace, chosen)}
          disabled={busy || !chosen}
        />
      </>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Transfer ownership" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        <Notice message={notice} />
        {query.data ? content(query.data) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  text: { fontSize: 15, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
