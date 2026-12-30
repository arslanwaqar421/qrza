import { useCallback } from "react";
import { Text, View } from "react-native";

import { listAccountsOf, revealAccountOf } from "../api/paymentAccounts";
import type { GroupWorkspace } from "../api/workspaces";
import { useQuery } from "../data/useQuery";
import { Loadable } from "./Loadable";
import { ProviderLogo } from "./ProviderLogo";
import { RevealNumber } from "./RevealNumber";
import { makeStyles, space } from "./theme";

/**
 * Where to send the money: the payee's active accounts, masked, each with a
 * reveal and copy. The API shows them only to someone who owes that person
 * (or has a payment to them waiting), never to a Viewer, and audits each reveal.
 */
export function PayeeAccounts({
  workspace,
  userId,
  name,
}: {
  workspace: Pick<GroupWorkspace, "id" | "role">;
  userId: string;
  name: string;
}) {
  const styles = useStyles();
  if (workspace.role === "viewer") {
    return (
      <Text style={styles.muted}>
        {`Ask ${name} where to send the money: Viewers can't see payment accounts.`}
      </Text>
    );
  }
  return <Accounts workspaceId={workspace.id} userId={userId} name={name} />;
}

function Accounts({
  workspaceId,
  userId,
  name,
}: {
  workspaceId: string;
  userId: string;
  name: string;
}) {
  const styles = useStyles();
  const load = useCallback(
    (signal: AbortSignal) => listAccountsOf(workspaceId, userId, signal),
    [workspaceId, userId],
  );
  const query = useQuery(load);
  const accounts = query.data;
  return (
    <View style={styles.list}>
      <Text style={styles.subtitle}>Where to pay {name}</Text>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={accounts !== undefined}
        onRetry={query.reload}
      >
        {accounts && accounts.length === 0 ? (
          <Text style={styles.muted}>{`${name} hasn't added a payment account yet.`}</Text>
        ) : null}
        {accounts?.map((account) => {
          const label = `${account.provider.name} ${account.masked_number}`;
          return (
            <View key={account.id} style={styles.account}>
              <View style={styles.payee}>
                <ProviderLogo provider={account.provider} />
                <View style={styles.names}>
                  <Text style={styles.body}>{account.account_title}</Text>
                  <Text style={styles.muted}>
                    {account.is_default ? `${label} · Default` : label}
                  </Text>
                </View>
              </View>
              <RevealNumber
                label={label}
                reveal={() => revealAccountOf(workspaceId, userId, account.id)}
              />
            </View>
          );
        })}
      </Loadable>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  list: { gap: space.xs },
  subtitle: { fontSize: 17, fontWeight: "600", color: colors.text },
  account: {
    gap: space.xs,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  payee: { flexDirection: "row", alignItems: "center", gap: 12 },
  names: { flex: 1 },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
