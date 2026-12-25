import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback } from "react";
import { Text, View } from "react-native";

import { AbortedError, SignedOutError } from "../../../../../api/errors";
import type { PersonRef } from "../../../../../api/expenses";
import { getGroup } from "../../../../../api/groups";
import {
  canAttachProof,
  getSettlement,
  METHOD_LABELS,
  STATUS_LABELS,
} from "../../../../../api/settlements";
import { getGroupWorkspace } from "../../../../../api/sharedGroups";
import { useSession } from "../../../../../auth/useSession";
import { formatMoment } from "../../../../../data/dates";
import { changeLabel, labelFor } from "../../../../../data/debtDetail";
import { formatAmount } from "../../../../../data/money";
import { useQuery } from "../../../../../data/useQuery";
import { Attachments } from "../../../../../ui/Attachments";
import { Button } from "../../../../../ui/Button";
import { Loadable } from "../../../../../ui/Loadable";
import { Row } from "../../../../../ui/Row";
import { Screen } from "../../../../../ui/Screen";
import { makeStyles, space } from "../../../../../ui/theme";

/**
 * One payment: who paid whom, how, where it stands and every step it went
 * through. Answering a pending payment happens in Settle up.
 */
export default function PaymentScreen() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", settlementId = "" } = useLocalSearchParams<{
    workspaceId: string;
    settlementId: string;
  }>();

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, payment] = await Promise.all([
        getGroupWorkspace(workspaceId, signal),
        getSettlement(workspaceId, settlementId, signal),
      ]);
      // The group says whether it's archived; one that can't be read is left
      // to Settle up and the server.
      const group = await getGroup(workspaceId, payment.group_id, signal).catch(
        (error: unknown) => {
          if (error instanceof AbortedError || error instanceof SignedOutError) throw error;
          return null;
        },
      );
      return { workspace, payment, group };
    },
    [workspaceId, settlementId],
  );
  const query = useQuery(load);
  const payment = query.data?.payment;

  const nameOf = (person: PersonRef) =>
    person.id === myId ? "You" : (person.display_name ?? "Former member");
  /** Who took a step: only the two people on the payment are named. */
  const actorName = (actorId: string) => {
    if (!payment) return "Someone";
    if (actorId === payment.payer.id) return nameOf(payment.payer);
    if (actorId === payment.recipient.id) return nameOf(payment.recipient);
    return "Someone else";
  };

  const headline = payment
    ? `${nameOf(payment.payer)} paid ${payment.recipient.id === myId ? "you" : nameOf(payment.recipient)}`
    : "";
  // Answering needs a pending payment the person receives or recorded, in an
  // active workspace and group, and a role other than Viewer.
  const canAnswer =
    !!query.data &&
    query.data.workspace.status === "active" &&
    query.data.workspace.role !== "viewer" &&
    (query.data.group === null || query.data.group.status === "active");
  const waitingOnMe =
    canAnswer &&
    !!payment &&
    payment.status === "pending" &&
    (payment.recipient.id === myId || payment.recorded_by === myId);

  return (
    <Screen>
      <Stack.Screen options={{ title: "Payment" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={payment !== undefined}
        onRetry={query.reload}
      >
        {payment ? (
          <>
            <View style={styles.header}>
              <Text style={styles.title}>
                {formatAmount(payment.amount.amount, payment.amount.currency)}
              </Text>
              <Text style={styles.subtitle}>{headline}</Text>
            </View>

            <View style={styles.list}>
              <Row title="Status" detail={labelFor(STATUS_LABELS, payment.status, "Unknown")} />
              <Row title="Method" detail={labelFor(METHOD_LABELS, payment.method, "Other")} />
              <Row title="Recorded by" detail={actorName(payment.recorded_by)} />
              <Row title="Recorded" detail={formatMoment(payment.created_at)} />
              {payment.completed_at ? (
                <Row title="Completed" detail={formatMoment(payment.completed_at)} />
              ) : null}
              {payment.responded_at && !payment.completed_at ? (
                <Row title="Answered" detail={formatMoment(payment.responded_at)} />
              ) : null}
            </View>
            {payment.note ? (
              <View style={styles.list}>
                <Text style={styles.label}>Note</Text>
                <Text style={styles.body}>{payment.note}</Text>
              </View>
            ) : null}
            {payment.response_note ? (
              <View style={styles.list}>
                <Text style={styles.label}>Reply</Text>
                <Text style={styles.body}>{payment.response_note}</Text>
              </View>
            ) : null}

            {waitingOnMe ? (
              <Button
                title="Answer in Settle up"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/settle",
                    params: { workspaceId, groupId: payment.group_id },
                  })
                }
              />
            ) : null}
            <Button
              title="Open debt"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/debts/[debtId]",
                  params: { workspaceId, debtId: payment.debt_id },
                })
              }
            />

            {query.data ? (
              <Attachments
                key={payment.id}
                workspaceId={workspaceId}
                target={{ kind: "settlements", id: payment.id }}
                purpose="settlement_proof"
                noun="Proof"
                heading="Proof"
                items={payment.attachments}
                nameOf={actorName}
                canAdd={canAttachProof(payment, myId, query.data.workspace, query.data.group)}
                addWarning="A proof can't be removed once it's added."
                onChanged={query.reload}
              />
            ) : null}

            <Text style={styles.heading} accessibilityRole="header">
              History
            </Text>
            <View style={styles.list}>
              {payment.history.map((change, index) => (
                <View key={`${change.created_at}-${index}`} style={styles.list}>
                  <Row
                    title={changeLabel(change)}
                    subtitle={`${actorName(change.actor_id)} · ${formatMoment(change.created_at)}`}
                  />
                  {change.note ? <Text style={styles.body}>{change.note}</Text> : null}
                </View>
              ))}
            </View>
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  subtitle: { fontSize: 17, color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  label: { fontSize: 14, fontWeight: "600", color: colors.muted },
  body: { fontSize: 15, color: colors.text },
  list: { gap: space.xs },
}));
