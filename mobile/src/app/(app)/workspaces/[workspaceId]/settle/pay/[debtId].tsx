import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback } from "react";
import { View } from "react-native";

import { getDebt } from "../../../../../../api/debts";
import { AbortedError, SignedOutError } from "../../../../../../api/errors";
import { getGroup } from "../../../../../../api/groups";
import { recordSettlement } from "../../../../../../api/settlements";
import { getGroupWorkspace } from "../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../auth/useSession";
import { formatMinor } from "../../../../../../data/expenseForm";
import { formatAmount } from "../../../../../../data/money";
import { minorUnits, payableUnits, whyCantPay } from "../../../../../../data/settleUp";
import { useQuery } from "../../../../../../data/useQuery";
import { Loadable } from "../../../../../../ui/Loadable";
import { RecordPaymentForm } from "../../../../../../ui/RecordPaymentForm";
import { Fact } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";

/** Record a payment against one debt. */
export default function RecordPayment() {
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", debtId = "" } = useLocalSearchParams<{
    workspaceId: string;
    debtId: string;
  }>();

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, debt] = await Promise.all([
        getGroupWorkspace(workspaceId, signal),
        getDebt(workspaceId, debtId, signal),
      ]);
      // The group says whether it's archived. A group that can't be read is
      // left to the server, which refuses a payment there anyway.
      const group = await getGroup(workspaceId, debt.group_id, signal).catch((error: unknown) => {
        if (error instanceof AbortedError || error instanceof SignedOutError) throw error;
        return null;
      });
      return { workspace, debt, group };
    },
    [workspaceId, debtId],
  );
  const query = useQuery(load);
  const data = query.data;

  const debt = data?.debt;
  const currency = debt?.outstanding.currency ?? "";
  const payable = debt ? payableUnits(debt) : null;
  const iOwe = !!debt && debt.debtor.id === myId;
  const outstanding = debt ? minorUnits(debt.outstanding.amount, currency) : null;
  // Payments waiting for an answer already count against the debt.
  const partlyPending = payable !== null && outstanding !== null && payable < outstanding;

  return (
    <Screen>
      <Stack.Screen options={{ title: "Record payment" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        {data && debt ? (
          <RecordPaymentForm
            workspace={data.workspace}
            group={data.group}
            myId={myId}
            other={iOwe ? debt.creditor : debt.debtor}
            iOwe={iOwe}
            currency={currency}
            payable={payable}
            blocked={whyCantPay(data.workspace, debt, myId, payable, data.group)}
            subject={debt.id}
            about={debt.expense_title ?? "Expense"}
            send={async ({ units, method, note }, key) => [
              await recordSettlement(
                workspaceId,
                {
                  debt_id: debt.id,
                  amount: { amount: formatMinor(units, currency), currency },
                  method,
                  note,
                },
                key,
              ),
            ]}
            reload={query.reload}
          >
            <View>
              <Fact label="Still owed" value={formatAmount(debt.outstanding.amount, currency)} />
              {partlyPending ? (
                <Fact
                  label="Left to pay"
                  note="After payments waiting to be confirmed"
                  value={formatAmount(formatMinor(payable, currency), currency)}
                />
              ) : null}
            </View>
          </RecordPaymentForm>
        ) : null}
      </Loadable>
    </Screen>
  );
}
