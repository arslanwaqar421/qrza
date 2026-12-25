import { Stack, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { ApiError, messageFor } from "../../../api/errors";
import {
  changeAccount,
  deactivateAccount,
  listMyAccounts,
  NICKNAME_MAX,
  type PaymentAccount,
  revealMyAccount,
  setDefaultAccount,
  TITLE_MAX,
  TITLE_MIN,
} from "../../../api/paymentAccounts";
import { useQuery } from "../../../data/useQuery";
import { Button } from "../../../ui/Button";
import { Loadable } from "../../../ui/Loadable";
import { Notice } from "../../../ui/Notice";
import { RevealNumber } from "../../../ui/RevealNumber";
import { ProviderLogo } from "../../../ui/ProviderLogo";
import { TextButton } from "../../../ui/TextButton";
import { Screen } from "../../../ui/Screen";
import { TextField } from "../../../ui/TextField";
import { makeStyles, space } from "../../../ui/theme";

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

function accountName(account: PaymentAccount): string {
  return `${account.provider.name} ${account.masked_number}`;
}

/** The signed-in person's payment accounts: where others can send them money. */
export default function PaymentAccounts() {
  const styles = useStyles();
  const router = useRouter();
  const query = useQuery(listMyAccounts);
  const accounts = query.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: "Payment accounts" }} />
      <Text style={styles.muted}>
        People who owe you see these, masked, when they pay you. QRZA only shows where to send
        money; it never moves money.
      </Text>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={accounts !== undefined}
        onRetry={query.reload}
      >
        {accounts && accounts.length === 0 ? (
          <Text style={styles.muted}>No payment accounts yet.</Text>
        ) : null}
        {accounts?.map((account) => (
          <AccountCard key={account.id} account={account} onChanged={query.reload} />
        ))}
        <Button title="Add a payment account" onPress={() => router.push("/payment-accounts/new")} />
      </Loadable>
    </Screen>
  );
}

function AccountCard({ account, onChanged }: { account: PaymentAccount; onChanged: () => void }) {
  const styles = useStyles();
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const active = account.status === "active";
  const name = accountName(account);
  const reveal = useCallback(() => revealMyAccount(account.id), [account.id]);

  async function run(action: () => Promise<unknown>, done: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await action();
      announce(done);
      onChanged();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  function confirmDeactivate() {
    Alert.alert(`Deactivate ${name}?`, "People who owe you won't see it any more.", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Deactivate",
        style: "destructive",
        onPress: () => void run(() => deactivateAccount(account.id), `${name} deactivated`),
      },
    ]);
  }

  const parts = [name, account.nickname, account.is_default && active ? "Default" : null];
  return (
    <View style={styles.card}>
      <View style={styles.account}>
        <ProviderLogo provider={account.provider} />
        <View style={styles.names}>
          <Text style={styles.title}>{account.account_title}</Text>
          <Text style={styles.muted}>
            {parts.filter(Boolean).join(" · ")}
            {active ? "" : " (deactivated)"}
          </Text>
        </View>
      </View>
      <RevealNumber reveal={reveal} label={name} ownAccount />
      <Notice message={notice} />
      {editing ? (
        <EditAccount
          account={account}
          onDone={(saved) => {
            setEditing(false);
            if (saved) onChanged();
          }}
          onStale={onChanged}
        />
      ) : null}
      {active && !editing ? (
        <View style={styles.actions}>
          <TextButton
            title="Edit"
            accessibilityLabel={`Edit ${name}`}
            onPress={() => setEditing(true)}
            disabled={busy}
          />
          {!account.is_default ? (
            <TextButton
              title="Make default"
              accessibilityLabel={`Make ${name} the default`}
              onPress={() => void run(() => setDefaultAccount(account.id), `${name} is the default`)}
              busy={busy}
            />
          ) : null}
          <TextButton
            title="Deactivate"
            accessibilityLabel={`Deactivate ${name}`}
            danger
            onPress={confirmDeactivate}
            disabled={busy}
          />
        </View>
      ) : null}
    </View>
  );
}

/** Title and nickname only: a different number is a new account. */
function EditAccount({
  account,
  onDone,
  onStale,
}: {
  account: PaymentAccount;
  onDone: (saved: boolean) => void;
  /** Read the account again; what was typed stays. */
  onStale: () => void;
}) {
  const styles = useStyles();
  const [title, setTitle] = useState(account.account_title);
  const [nickname, setNickname] = useState(account.nickname ?? "");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | undefined>(undefined);
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);

  async function save() {
    if (inFlight.current) return;
    const nextTitle = title.trim();
    const nextNickname = nickname.trim() || null;
    if ([...nextTitle].length < TITLE_MIN) {
      setError(`Enter at least ${TITLE_MIN} characters.`);
      return;
    }
    setError(undefined);
    const changes = {
      ...(nextTitle !== account.account_title ? { account_title: nextTitle } : {}),
      ...(nextNickname !== account.nickname ? { nickname: nextNickname } : {}),
    };
    if (Object.keys(changes).length === 0) {
      onDone(false);
      return;
    }
    inFlight.current = true;
    setSaving(true);
    setNotice(null);
    try {
      await changeAccount(account, changes);
      announce("Payment account saved");
      onDone(true);
    } catch (caught) {
      const conflict = caught instanceof ApiError && caught.code === "version_conflict";
      const message = conflict
        ? "This account changed since you opened it. It has been reloaded; check it and save again."
        : messageFor(caught);
      setNotice(message);
      announce(message);
      if (conflict) onStale();
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return (
    <View style={styles.box}>
      <TextField
        label="Account title"
        value={title}
        onChangeText={setTitle}
        error={error}
        maxLength={TITLE_MAX}
        editable={!saving}
      />
      <TextField
        label="Nickname (optional)"
        value={nickname}
        onChangeText={setNickname}
        maxLength={NICKNAME_MAX}
        editable={!saving}
      />
      <Notice message={notice} />
      <Button title="Save" onPress={() => void save()} busy={saving} />
      <Button title="Cancel" variant="secondary" onPress={() => onDone(false)} disabled={saving} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    gap: space.xs,
    paddingVertical: space.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  account: { flexDirection: "row", alignItems: "center", gap: 12 },
  names: { flex: 1 },
  title: { fontSize: 17, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  actions: { flexDirection: "row", flexWrap: "wrap", columnGap: space.lg },
  box: { gap: space.xs },
}));
