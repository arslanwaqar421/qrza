import { Stack, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text } from "react-native";

import { messageFor } from "../../../api/errors";
import {
  createWorkspace,
  CURRENCIES,
  type SettlementPolicy,
  WORKSPACE_DESCRIPTION_MAX,
  WORKSPACE_NAME_MAX,
} from "../../../api/workspaces";
import {
  POLICY_OPTIONS,
  workspaceDescriptionError,
  workspaceNameError,
} from "../../../data/workspaceForm";
import { Button } from "../../../ui/Button";
import { Choice } from "../../../ui/Choice";
import { Notice } from "../../../ui/Notice";
import { Screen } from "../../../ui/Screen";
import { TextField } from "../../../ui/TextField";
import { colors } from "../../../ui/theme";

const CURRENCY_OPTIONS = CURRENCIES.map((code) => ({ value: code, label: code }));

export default function NewWorkspace() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [currency, setCurrency] = useState<string>("PKR");
  const [policy, setPolicy] = useState<SettlementPolicy>("automatic");
  const [errors, setErrors] = useState<{ name?: string; description?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
    const found = {
      name: workspaceNameError(name),
      description: workspaceDescriptionError(description),
    };
    setErrors(found);
    setNotice(null);
    if (found.name || found.description) {
      AccessibilityInfo.announceForAccessibility((found.name ?? found.description) as string);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      const created = await createWorkspace({
        name: name.trim(),
        description: description.trim() || null,
        base_currency: currency,
        settlement_policy: policy,
      });
      router.replace({ pathname: "/workspaces/[workspaceId]", params: { workspaceId: created.id } });
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "New workspace" }} />
      <Text style={styles.muted}>
        A workspace holds the groups and people you share expenses with, like a family or a flat.
      </Text>
      <Notice message={notice} />
      <TextField
        label="Name"
        value={name}
        onChangeText={setName}
        error={errors.name}
        // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
        maxLength={WORKSPACE_NAME_MAX * 2}
        editable={!busy}
      />
      <TextField
        label="Description (optional)"
        value={description}
        onChangeText={setDescription}
        error={errors.description}
        maxLength={WORKSPACE_DESCRIPTION_MAX * 2}
        editable={!busy}
      />
      <Choice
        label="Currency"
        options={CURRENCY_OPTIONS}
        value={currency}
        onChange={setCurrency}
        disabled={busy}
      />
      <Choice
        label="When someone records a payment"
        options={POLICY_OPTIONS}
        value={policy}
        onChange={setPolicy}
        disabled={busy}
      />
      <Button title="Create workspace" onPress={submit} busy={busy} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  muted: { fontSize: 15, color: colors.muted },
});
