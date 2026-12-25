import { useCallback } from "react";
import { Alert, Text, View } from "react-native";

import {
  acceptTransfer,
  canAcceptOwnership,
  declineTransfer,
  getPendingTransfer,
  personName,
} from "../api/ownershipTransfers";
import type { Workspace } from "../api/workspaces";
import { formatMoment } from "../data/dates";
import { useQuery } from "../data/useQuery";
import { useTransferAction } from "../data/useTransferAction";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { makeStyles, radius, space } from "./theme";

type Props = { workspace: Workspace; myId: string | null; onAccepted: () => void };

/**
 * An ownership offer made to the signed-in person. Nothing shows while it loads
 * or if it can't be read: it stays pending and shows on the next visit.
 */
export function OwnershipOfferCard({ workspace, myId, onAccepted }: Props) {
  const styles = useStyles();
  const load = useCallback(
    async (signal: AbortSignal) => ({ transfer: await getPendingTransfer(workspace.id, signal) }),
    [workspace.id],
  );
  const query = useQuery(load);
  const { busy, notice, run } = useTransferAction(query);
  const pending = query.error ? null : query.data?.transfer;
  const transfer = pending && pending.to_user.id === myId ? pending : null;
  // The message outlives the offer it was about.
  if (!transfer) return <Notice message={notice} />;
  const from = personName(transfer.from_user);
  const transferId = transfer.id;

  function confirmAccept() {
    Alert.alert(
      `Become the Owner of ${workspace.name}?`,
      `${from} becomes an Admin.`,
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Accept",
          onPress: () => run(() => acceptTransfer(workspace.id, transferId), onAccepted),
        },
      ],
    );
  }

  function confirmDecline() {
    Alert.alert(`Decline ownership of ${workspace.name}?`, `${from} stays the Owner.`, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Decline",
        style: "destructive",
        onPress: () => run(() => declineTransfer(workspace.id, transferId)),
      },
    ]);
  }

  return (
    <View style={styles.card}>
      <Text style={styles.text}>
        {`${from} offered you ownership of ${workspace.name}. If you accept, you become the Owner and ${from} becomes an Admin. The offer expires on ${formatMoment(transfer.expires_at)}.`}
      </Text>
      <Notice message={notice} />
      {canAcceptOwnership(workspace) ? (
        <Button title="Accept ownership" onPress={confirmAccept} disabled={busy} />
      ) : null}
      <Button title="Decline" variant="secondary" onPress={confirmDecline} disabled={busy} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    gap: space.xs,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.primary,
  },
  text: { fontSize: 15, color: colors.text },
}));
