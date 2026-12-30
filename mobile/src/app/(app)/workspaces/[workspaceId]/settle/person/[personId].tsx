import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { Text, View } from "react-native";

import { listMyOpenDebts } from "../../../../../../api/debts";
import { listGroupNames } from "../../../../../../api/groups";
import { listSettlements, recordTogether } from "../../../../../../api/settlements";
import { getGroupWorkspace } from "../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../auth/useSession";
import { formatMinor } from "../../../../../../data/expenseForm";
import { formatAmount } from "../../../../../../data/money";
import { type Bill, billsBetween, spread, totalOf } from "../../../../../../data/together";
import { useQuery } from "../../../../../../data/useQuery";
import { Loadable } from "../../../../../../ui/Loadable";
import { RecordPaymentForm } from "../../../../../../ui/RecordPaymentForm";
import { Fact } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { TextButton } from "../../../../../../ui/TextButton";
import { makeStyles, space } from "../../../../../../ui/theme";

/**
 * Pay one person, or record money from them, for every bill between the two at
 * once: in the whole workspace, or in one group when opened from it.
 */
export default function PayPerson() {
  const styles = useStyles();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", personId = "", ...params } = useLocalSearchParams<{
    workspaceId: string;
    personId: string;
    groupId?: string;
  }>();
  const groupId = params.groupId || undefined;

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, debts, pending, groups] = await Promise.all([
        getGroupWorkspace(workspaceId, signal),
        listMyOpenDebts(workspaceId, signal, { counterparty_id: personId, group_id: groupId }),
        listSettlements(workspaceId, signal, { status: "pending", group_id: groupId }),
        listGroupNames(workspaceId, signal),
      ]);
      // Nothing can be paid in an archived group, so its bills are left out.
      const archived = new Set(groups.filter((g) => g.status !== "active").map((g) => g.id));
      return { workspace, debts: debts.filter((debt) => !archived.has(debt.group_id)), pending };
    },
    [workspaceId, personId, groupId],
  );
  const query = useQuery(load);
  const data = query.data;
  // Which way the money goes when each owes the other; the larger side first.
  const [side, setSide] = useState<"iOwe" | "theyOwe" | null>(null);

  const between = data && myId ? billsBetween(data.debts, data.pending, myId, personId) : null;
  const iOwe =
    side !== null
      ? side === "iOwe"
      : !between || totalOf(between.iOwe) >= totalOf(between.theyOwe);
  const bills = between ? (iOwe ? between.iOwe : between.theyOwe) : [];
  const waiting = between ? between.waiting[iOwe ? "iOwe" : "theyOwe"] : BigInt(0);
  const otherWay = between ? totalOf(iOwe ? between.theyOwe : between.iOwe) : BigInt(0);
  const currency = data?.debts[0]?.outstanding.currency ?? data?.workspace.base_currency ?? "";
  const total = totalOf(bills);
  const name = between?.other?.display_name ?? "Former member";
  const money = (units: bigint) => formatAmount(formatMinor(units, currency), currency);

  let blocked: string | null = null;
  if (data?.workspace.status !== "active") {
    blocked = "This workspace is archived, so payments can't be recorded.";
  } else if (between === null) blocked = "These debts can't be read right now. Try again later.";
  else if (bills.length === 0) {
    blocked = between.other
      ? "Payments waiting to be confirmed already cover what is owed. They need an answer first."
      : "Nothing is left to pay between you two.";
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Record payment" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        {data ? (
          <RecordPaymentForm
            // The other way round is another payment, with its own amount and key.
            key={iOwe ? "iOwe" : "theyOwe"}
            workspace={data.workspace}
            group={null}
            myId={myId}
            other={between?.other ?? null}
            iOwe={iOwe}
            currency={currency}
            payable={total}
            blocked={blocked}
            subject={`${workspaceId} ${groupId ?? ""} ${personId} ${iOwe}`}
            about={bills.length === 1 ? bills[0].title : `${bills.length} bills`}
            below={(units) => <Covers units={units} bills={bills} money={money} />}
            send={({ units, method, note }, key) => {
              // Whatever is read again after this, the form stays the same payment.
              setSide(iOwe ? "iOwe" : "theyOwe");
              return recordTogether(
                workspaceId,
                {
                  items: spread(units, bills).map((part) => ({
                    debt_id: part.debtId,
                    amount: { amount: formatMinor(part.units, currency), currency },
                  })),
                  method,
                  note,
                },
                key,
              );
            }}
            reload={query.reload}
          >
            <View>
              <Fact
                label={iOwe ? "You owe" : "Owed to you"}
                note={
                  waiting > BigInt(0)
                    ? `${money(waiting)} more is waiting for ${iOwe ? name : "you"} to confirm`
                    : undefined
                }
                value={money(total)}
              />
              {otherWay > BigInt(0) ? (
                <View style={styles.other}>
                  <Text style={styles.muted}>
                    {iOwe
                      ? `${name} also owes you ${money(otherWay)}. Record that separately.`
                      : `You also owe ${name} ${money(otherWay)}. Record that separately.`}
                  </Text>
                  <TextButton
                    title={iOwe ? `Record money from ${name}` : `Pay ${name}`}
                    onPress={() => setSide(iOwe ? "theyOwe" : "iOwe")}
                  />
                </View>
              ) : null}
            </View>
          </RecordPaymentForm>
        ) : null}
      </Loadable>
    </Screen>
  );
}

/** Which bills the amount pays, when it is more than one or not all of them. */
function Covers({
  units,
  bills,
  money,
}: {
  units: bigint;
  bills: Bill[];
  money: (units: bigint) => string;
}) {
  const styles = useStyles();
  if (bills.length < 2) return null;
  const paid = new Map(spread(units, bills).map((part) => [part.debtId, part.units]));
  return (
    <View style={styles.covers}>
      <Text style={styles.muted}>
        {paid.size === bills.length && units === totalOf(bills)
          ? "Pays every bill:"
          : "Pays the oldest bills first:"}
      </Text>
      {bills
        .filter((bill) => paid.has(bill.debtId))
        .map((bill) => {
          const part = paid.get(bill.debtId) ?? BigInt(0);
          return (
            <Fact
              key={bill.debtId}
              label={bill.title}
              note={part < bill.payable ? `of ${money(bill.payable)}` : undefined}
              value={money(part)}
            />
          );
        })}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  other: { gap: space.xs, alignItems: "flex-start" },
  covers: { gap: space.xs },
  muted: { fontSize: 15, color: colors.muted },
}));
