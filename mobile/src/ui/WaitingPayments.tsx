import { useRouter } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Pressable, Text, View } from "react-native";

import { SignedOutError } from "../api/errors";
import type { WaitingPayment } from "../api/home";
import { confirmSettlement } from "../api/settlements";
import { formatShort } from "../data/money";
import { confirmError } from "../data/settleUp";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { Notice } from "./Notice";
import { makeStyles, radius, space, useColors } from "./theme";

const SHOWN = 2;

type Props = {
  payments: WaitingPayment[];
  /** The balances changed: read them again. */
  onConfirmed: () => void;
};

/**
 * Payments to the signed-in person that they have yet to say arrived. Confirm does
 * it here; the rest of the card opens the payment, where it can be rejected.
 */
export function WaitingPayments({ payments, onConfirmed }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const [confirmed, setConfirmed] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ id: string; message: string } | null>(null);
  const [showAll, setShowAll] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // One just confirmed goes at once, before the balances are read again.
  const waiting = payments.filter((payment) => !confirmed.includes(payment.settlement_id));
  const shown = showAll ? waiting : waiting.slice(0, SHOWN);
  const more = waiting.length - shown.length;

  async function confirm({ settlement_id: id, workspace_id: workspaceId }: WaitingPayment) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(id);
    setProblem(null);
    try {
      await confirmSettlement(workspaceId, id);
      if (!mounted.current) return;
      setConfirmed((before) => [...before, id]);
      AccessibilityInfo.announceForAccessibility("Payment confirmed");
      onConfirmed();
    } catch (error) {
      if (!mounted.current || error instanceof SignedOutError) return;
      const message = confirmError(error);
      setProblem({ id, message });
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      if (mounted.current) setBusy(null);
    }
  }

  if (waiting.length === 0 && confirmed.length === 0) return null;
  return (
    <View style={styles.list}>
      {confirmed.length > 0 ? (
        <View style={styles.done}>
          <Icon name="check" color={colors.owed} size={22} weight={2.4} />
          <Text style={styles.strong}>Payment confirmed</Text>
        </View>
      ) : null}
      {shown.map((payment) => (
        <PaymentCard
          key={payment.settlement_id}
          payment={payment}
          busy={busy === payment.settlement_id}
          problem={problem?.id === payment.settlement_id ? problem.message : null}
          onConfirm={() => void confirm(payment)}
        />
      ))}
      {more > 0 ? (
        <Button
          title={`Show ${more} more ${more === 1 ? "payment" : "payments"}`}
          variant="secondary"
          onPress={() => setShowAll(true)}
        />
      ) : null}
    </View>
  );
}

function PaymentCard({
  payment,
  busy,
  problem,
  onConfirm,
}: {
  payment: WaitingPayment;
  busy: boolean;
  problem: string | null;
  onConfirm: () => void;
}) {
  const styles = useStyles();
  const router = useRouter();
  const amount = formatShort(payment.amount.amount, payment.amount.currency);
  const who = payment.payer.display_name ?? "Someone";
  return (
    <View style={styles.card}>
      <View style={styles.line}>
        <Pressable
          accessibilityRole="button"
          accessibilityHint="Opens the payment, where you can also say it didn't arrive"
          onPress={() =>
            router.push({
              pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
              params: {
                workspaceId: payment.workspace_id,
                settlementId: payment.settlement_id,
              },
            })
          }
          style={({ pressed }) => [styles.text, pressed ? styles.pressed : null]}
        >
          <Text style={styles.strong}>{`${who} paid you ${amount}`}</Text>
          <Text style={styles.body}>{`for ${payment.group_name}. Did you get it?`}</Text>
        </Pressable>
        <Button
          title="Confirm"
          accessibilityLabel={`Confirm ${amount} from ${who}`}
          busy={busy}
          onPress={onConfirm}
        />
      </View>
      <Notice message={problem} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  list: { gap: space.sm },
  card: {
    gap: space.sm,
    paddingVertical: 14,
    paddingLeft: 16,
    paddingRight: 14,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
  },
  line: { flexDirection: "row", alignItems: "center", gap: 12 },
  text: { flex: 1, minHeight: 44, justifyContent: "center" },
  pressed: { opacity: 0.6 },
  strong: { fontSize: 15, fontWeight: "700", color: colors.text },
  body: { fontSize: 15, color: colors.text },
  done: {
    minHeight: 50,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 16,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
  },
}));
