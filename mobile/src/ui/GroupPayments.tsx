import { useRouter } from "expo-router";
import { useCallback } from "react";
import { Text, View } from "react-native";

import type { PersonRef } from "../api/expenses";
import { listSettlementsPage, METHOD_LABELS, STATUS_LABELS } from "../api/settlements";
import { formatMoment } from "../data/dates";
import { formatAmount } from "../data/money";
import { useQuery } from "../data/useQuery";
import { Loadable } from "./Loadable";
import { Row } from "./Row";
import { makeStyles, space } from "./theme";

/**
 * The group's latest payments: who paid whom, how and where each stands. They
 * load on their own, so a failure here keeps the rest of the group shown.
 */
export function GroupPayments({
  workspaceId,
  groupId,
  myId,
}: {
  workspaceId: string;
  groupId: string;
  myId: string | null;
}) {
  const styles = useStyles();
  const router = useRouter();
  const load = useCallback(
    (signal: AbortSignal) => listSettlementsPage(workspaceId, { group_id: groupId }, signal),
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const payments = (query.data?.data ?? []).filter((payment) => payment.group_id === groupId);
  const nameOf = (person: PersonRef) =>
    person.id === myId ? "You" : (person.display_name ?? "Former participant");

  return (
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={query.data !== undefined}
      onRetry={query.reload}
    >
      {query.data && payments.length === 0 ? (
        <Text style={styles.muted}>No payments recorded in this group yet.</Text>
      ) : null}
      {payments.length > 0 ? (
        <View>
          {payments.map((payment) => {
            const status = STATUS_LABELS[payment.status] ?? "Unknown";
            const amount = formatAmount(payment.amount.amount, payment.amount.currency);
            return (
              <Row
                key={payment.id}
                title={`${nameOf(payment.payer)} → ${nameOf(payment.recipient)}`}
                subtitle={`${METHOD_LABELS[payment.method] ?? "Other"} · ${status} · ${formatMoment(payment.created_at)}`}
                detail={amount}
                tone="none"
                // The arrow reads badly aloud.
                accessibilityLabel={`${nameOf(payment.payer)} paid ${payment.recipient.id === myId ? "you" : nameOf(payment.recipient)}, ${amount}, ${status}`}
                accessibilityHint="Opens the payment"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
                    params: { workspaceId, settlementId: payment.id },
                  })
                }
              />
            );
          })}
        </View>
      ) : null}
      {query.data?.next_cursor != null ? (
        <Text style={styles.muted}>Showing the latest payments.</Text>
      ) : null}
    </Loadable>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.sm },
}));
