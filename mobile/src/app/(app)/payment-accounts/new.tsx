import { Stack, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { messageFor } from "../../../api/errors";
import {
  addAccount,
  listProviders,
  NICKNAME_MAX,
  NUMBER_MAX,
  type NewPaymentAccount,
  TITLE_MAX,
  TITLE_MIN,
} from "../../../api/paymentAccounts";
import { useQuery } from "../../../data/useQuery";
import { Button } from "../../../ui/Button";
import { Loadable } from "../../../ui/Loadable";
import { Notice } from "../../../ui/Notice";
import { ProviderLogo } from "../../../ui/ProviderLogo";
import { Options } from "../../../ui/Options";
import { TextButton } from "../../../ui/TextButton";
import { Screen } from "../../../ui/Screen";
import { TextField } from "../../../ui/TextField";
import { makeStyles, space } from "../../../ui/theme";

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

type Errors = { provider?: string; title?: string; number?: string; iban?: string };

/** Add a bank account (by its IBAN) or a mobile wallet (by its number). */
export default function AddPaymentAccount() {
  const styles = useStyles();
  const router = useRouter();
  const query = useQuery(listProviders);
  const providers = query.data;
  const [providerId, setProviderId] = useState("");
  const [picking, setPicking] = useState(false);
  const [title, setTitle] = useState("");
  const [number, setNumber] = useState("");
  const [iban, setIban] = useState("");
  const [nickname, setNickname] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);
  const provider = providers?.find((p) => p.id === providerId);
  const bank = provider?.kind === "bank";

  async function save() {
    if (inFlight.current) return;
    const found: Errors = {};
    if (!provider) found.provider = "Choose a bank or wallet.";
    if ([...title.trim()].length < TITLE_MIN) found.title = `Enter at least ${TITLE_MIN} characters.`;
    if (bank && iban.trim() === "") found.iban = "Enter the account's IBAN.";
    if (provider && !bank && number.trim() === "") found.number = "Enter the mobile number.";
    setErrors(found);
    const first = Object.values(found)[0];
    if (first || !provider) {
      if (first) announce(first);
      return;
    }
    const body: NewPaymentAccount = { provider_id: provider.id, account_title: title.trim() };
    if (number.trim()) body.account_number = number.trim();
    if (bank) body.iban = iban.trim();
    if (nickname.trim()) body.nickname = nickname.trim();
    inFlight.current = true;
    setSaving(true);
    setNotice(null);
    try {
      await addAccount(body);
      announce("Payment account added");
      router.back();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Add payment account" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={providers !== undefined}
        onRetry={query.reload}
      >
        <View style={styles.form}>
          {provider && !picking ? (
            <View style={styles.picked}>
              <ProviderLogo provider={provider} />
              <Text style={styles.name}>{provider.name}</Text>
              <TextButton
                title="Change"
                accessibilityLabel="Change the bank or wallet"
                disabled={saving}
                onPress={() => setPicking(true)}
              />
            </View>
          ) : (
            <View>
              <Text style={styles.muted}>Choose where people can send you money.</Text>
              <Options
                label="Bank or wallet"
                options={(providers ?? []).map((p) => ({
                  value: p.id,
                  label: p.name,
                  leading: <ProviderLogo provider={p} />,
                }))}
                value={providerId}
                onChange={(id) => {
                  setProviderId(id);
                  setPicking(false);
                }}
                disabled={saving}
              />
            </View>
          )}
          <Notice message={errors.provider ?? null} />
          {provider ? (
            <>
              <TextField
                label="Account title"
                value={title}
                onChangeText={setTitle}
                error={errors.title}
                maxLength={TITLE_MAX}
                editable={!saving}
                placeholder="The name on the account"
              />
              {bank ? (
                <>
                  <TextField
                    label="IBAN"
                    value={iban}
                    onChangeText={setIban}
                    error={errors.iban}
                    maxLength={NUMBER_MAX}
                    autoCapitalize="characters"
                    autoCorrect={false}
                    editable={!saving}
                    placeholder="PK36SCBL0000001123456702"
                  />
                  <TextField
                    label="Account number (optional)"
                    value={number}
                    onChangeText={setNumber}
                    maxLength={NUMBER_MAX}
                    keyboardType="number-pad"
                    editable={!saving}
                  />
                </>
              ) : (
                <TextField
                  label="Mobile number"
                  value={number}
                  onChangeText={setNumber}
                  error={errors.number}
                  maxLength={NUMBER_MAX}
                  keyboardType="phone-pad"
                  editable={!saving}
                  placeholder="03XXXXXXXXX"
                />
              )}
              <TextField
                label="Nickname (optional)"
                value={nickname}
                onChangeText={setNickname}
                maxLength={NICKNAME_MAX}
                editable={!saving}
              />
            </>
          ) : null}
          <Notice message={notice} />
          <Button title="Add account" onPress={() => void save()} busy={saving} />
        </View>
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  form: { gap: space.md },
  picked: { flexDirection: "row", alignItems: "center", gap: 12 },
  name: { flex: 1, fontSize: 17, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
}));
