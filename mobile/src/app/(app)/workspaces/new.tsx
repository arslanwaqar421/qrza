import { Stack, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { ApiError, messageFor } from "../../../api/errors";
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
import { useSession } from "../../../auth/useSession";
import { Button } from "../../../ui/Button";
import { Choice } from "../../../ui/Choice";
import { Notice } from "../../../ui/Notice";
import { Screen } from "../../../ui/Screen";
import { TextField } from "../../../ui/TextField";
import { makeStyles } from "../../../ui/theme";
import { VerifyEmailBanner } from "../../../ui/VerifyEmailBanner";

const CURRENCY_OPTIONS = CURRENCIES.map((code) => ({ value: code, label: code }));

export default function NewWorkspace() {
  const styles = useStyles();
  const router = useRouter();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [currency, setCurrency] = useState<string>("PKR");
  const [policy, setPolicy] = useState<SettlementPolicy>("automatic");
  const [errors, setErrors] = useState<{ name?: string; description?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [needsVerifiedEmail, setNeedsVerifiedEmail] = useState(false);
  const inFlight = useRef(false);
  const state = useSession();
  const email = state.status === "signedIn" ? state.user.email : null;

  async function submit() {
    if (inFlight.current) return;
    const found = {
      name: workspaceNameError(name),
      description: workspaceDescriptionError(description),
    };
    setErrors(found);
    setNotice(null);
    setNeedsVerifiedEmail(false);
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
      if (error instanceof ApiError && error.code === "email_not_verified" && email) {
        // The API creates workspaces only for a verified email address.
        setNeedsVerifiedEmail(true);
        AccessibilityInfo.announceForAccessibility("Verify your email to create a workspace.");
        inFlight.current = false;
        setBusy(false);
        return;
      }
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
      {needsVerifiedEmail && email ? (
        <VerifyEmailBanner email={email} purpose="create a workspace" />
      ) : null}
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

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
