import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { messageFor } from "../../../../api/errors";
import {
  archiveWorkspace,
  canArchiveWorkspace,
  canEditWorkspace,
  canRestoreWorkspace,
  CURRENCIES,
  getWorkspace,
  restoreWorkspace,
  type SettlementPolicy,
  type Workspace,
  updateSettings,
  updateWorkspace,
  WORKSPACE_DESCRIPTION_MAX,
  WORKSPACE_NAME_MAX,
} from "../../../../api/workspaces";
import { useQuery } from "../../../../data/useQuery";
import {
  changesFrom,
  POLICY_OPTIONS,
  workspaceDescriptionError,
  workspaceNameError,
} from "../../../../data/workspaceForm";
import { Button } from "../../../../ui/Button";
import { Choice } from "../../../../ui/Choice";
import { Loadable } from "../../../../ui/Loadable";
import { Notice } from "../../../../ui/Notice";
import { PictureEditor } from "../../../../ui/PictureEditor";
import { Screen } from "../../../../ui/Screen";
import { TextField } from "../../../../ui/TextField";
import { makeStyles, space } from "../../../../ui/theme";

const CURRENCY_OPTIONS = CURRENCIES.map((code) => ({ value: code, label: code }));

export default function WorkspaceSettings() {
  const styles = useStyles();
  const router = useRouter();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback((signal: AbortSignal) => getWorkspace(workspaceId, signal), [workspaceId]);
  const query = useQuery(load);
  // The workspace as the restore call returned it, until the screen loads again.
  const [restored, setRestored] = useState<Workspace | null>(null);
  const workspace = restored?.id === workspaceId ? restored : query.data;

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [currency, setCurrency] = useState<string>("PKR");
  const [policy, setPolicy] = useState<SettlementPolicy>("automatic");
  const [errors, setErrors] = useState<{ name?: string; description?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "archive" | "restore" | null>(null);
  const inFlight = useRef(false);
  const filledFor = useRef<string | null>(null);

  // Fill the form once per workspace, not on every refetch, so edits survive.
  useEffect(() => {
    if (!workspace || filledFor.current === workspace.id) return;
    filledFor.current = workspace.id;
    setName(workspace.name);
    setDescription(workspace.description ?? "");
    setCurrency(workspace.base_currency);
    setPolicy(workspace.settlement_policy);
  }, [workspace]);

  function fail(error: unknown) {
    const message = messageFor(error);
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
  }

  async function save() {
    if (!workspace || inFlight.current) return;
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
    const { details, settings } = changesFrom(workspace, { name, description, currency, policy });
    const sendDetails = Object.keys(details).length > 0;
    const sendSettings = Object.keys(settings).length > 0;
    if (!sendDetails && !sendSettings) {
      router.back();
      return;
    }
    inFlight.current = true;
    setBusy("save");
    try {
      if (sendDetails) await updateWorkspace(workspace.id, details);
      if (sendSettings) await updateSettings(workspace.id, settings);
      router.back();
    } catch (error) {
      fail(error);
      // The details may have saved before the settings failed: compare with the
      // workspace as it is now, so Save sends only what is still different.
      query.reload();
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirmArchive() {
    if (!workspace) return;
    Alert.alert(
      `Archive ${workspace.name}?`,
      "Everyone keeps read-only access. No one can add expenses or change anything in it again.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Archive",
          style: "destructive",
          onPress: async () => {
            if (inFlight.current) return;
            inFlight.current = true;
            setBusy("archive");
            try {
              await archiveWorkspace(workspace.id);
              router.dismissTo("/");
            } catch (error) {
              fail(error);
              inFlight.current = false;
              setBusy(null);
            }
          },
        },
      ],
    );
  }

  function confirmRestore() {
    if (!workspace) return;
    Alert.alert(`Restore ${workspace.name}?`, "Members can make changes again.", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Restore",
        onPress: async () => {
          if (inFlight.current) return;
          inFlight.current = true;
          setBusy("restore");
          setNotice(null);
          try {
            setRestored(await restoreWorkspace(workspace.id));
          } catch (error) {
            fail(error);
          } finally {
            inFlight.current = false;
            setBusy(null);
          }
        },
      },
    ]);
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Workspace settings" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={workspace !== undefined}
        onRetry={query.reload}
      >
        {workspace && !canEditWorkspace(workspace) ? (
          <Text style={styles.muted}>
            {workspace.status === "archived"
              ? "This workspace is archived, so it can't be changed."
              : "Only the workspace Owner and Admins can change it."}
          </Text>
        ) : null}
        {workspace && canRestoreWorkspace(workspace) ? (
          <>
            <Notice message={notice} />
            <Button
              title="Restore workspace"
              onPress={confirmRestore}
              busy={busy === "restore"}
              disabled={busy !== null}
            />
          </>
        ) : null}
        {workspace && canEditWorkspace(workspace) ? (
          <>
            <Notice message={notice} />
            <PictureEditor
              target={{ kind: "logo", workspaceId: workspace.id }}
              name={workspace.name}
              id={workspace.logo_id}
              noun="logo"
              hint="Everyone in the workspace sees it. A square image works best; a wide one is shown whole."
              onChanged={query.reload}
            />
            <TextField
              label="Name"
              value={name}
              onChangeText={setName}
              error={errors.name}
              // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
              maxLength={WORKSPACE_NAME_MAX * 2}
              editable={busy === null}
            />
            <TextField
              label="Description (optional)"
              value={description}
              onChangeText={setDescription}
              error={errors.description}
              maxLength={WORKSPACE_DESCRIPTION_MAX * 2}
              editable={busy === null}
            />
            <Choice
              label="Currency"
              options={CURRENCY_OPTIONS}
              // Once locked (also mid-edit), show the currency the workspace keeps.
              value={workspace.currency_locked ? workspace.base_currency : currency}
              onChange={setCurrency}
              disabled={busy !== null || workspace.currency_locked}
            />
            {workspace.currency_locked ? (
              <Text style={styles.muted}>
                The currency is locked: the workspace already has an expense.
              </Text>
            ) : null}
            <Choice
              label="When someone records a payment"
              options={POLICY_OPTIONS}
              value={policy}
              onChange={setPolicy}
              disabled={busy !== null}
            />
            <Text style={styles.muted}>
              A change applies to payments recorded afterwards; ones waiting for confirmation keep
              the rule they were recorded under.
            </Text>
            <Button
              title="Save changes"
              onPress={save}
              busy={busy === "save"}
              disabled={busy !== null}
            />
            {canArchiveWorkspace(workspace) ? (
              <View style={styles.danger}>
                <Button
                  title="Archive workspace"
                  variant="danger"
                  onPress={confirmArchive}
                  busy={busy === "archive"}
                  disabled={busy !== null}
                />
              </View>
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  danger: { marginTop: space.lg },
}));
