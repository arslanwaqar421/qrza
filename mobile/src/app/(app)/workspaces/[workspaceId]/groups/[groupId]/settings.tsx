import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { messageFor } from "../../../../../../api/errors";
import {
  archiveGroup,
  canManageGroup,
  GROUP_DESCRIPTION_MAX,
  GROUP_NAME_MAX,
  groupChangesFrom,
  loadGroupWithWorkspace,
  updateGroup,
} from "../../../../../../api/groups";
import { descriptionError, nameError } from "../../../../../../data/textRules";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { PictureEditor } from "../../../../../../ui/PictureEditor";
import { Screen } from "../../../../../../ui/Screen";
import { TextField } from "../../../../../../ui/TextField";
import { makeStyles, space } from "../../../../../../ui/theme";

export default function GroupSettings() {
  const styles = useStyles();
  const router = useRouter();
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    (signal: AbortSignal) => loadGroupWithWorkspace(workspaceId, groupId, signal),
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const group = query.data?.group;
  const manageable = !!workspace && !!group && canManageGroup(workspace, group);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [errors, setErrors] = useState<{ name?: string; description?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "archive" | null>(null);
  const inFlight = useRef(false);
  const filledFor = useRef<string | null>(null);

  // Fill the form once per group, not on every refetch, so edits survive.
  useEffect(() => {
    if (!group || filledFor.current === group.id) return;
    filledFor.current = group.id;
    setName(group.name);
    setDescription(group.description ?? "");
  }, [group]);

  function fail(error: unknown) {
    const message = messageFor(error);
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
    inFlight.current = false;
    setBusy(null);
  }

  async function save() {
    if (!group || inFlight.current) return;
    const found = {
      name: nameError(name, GROUP_NAME_MAX),
      description: descriptionError(description, GROUP_DESCRIPTION_MAX),
    };
    setErrors(found);
    setNotice(null);
    if (found.name || found.description) {
      AccessibilityInfo.announceForAccessibility((found.name ?? found.description) as string);
      return;
    }
    const changes = groupChangesFrom(group, { name, description });
    if (Object.keys(changes).length === 0) {
      router.back();
      return;
    }
    inFlight.current = true;
    setBusy("save");
    try {
      await updateGroup(workspaceId, group.id, changes);
      router.back();
    } catch (error) {
      fail(error);
    }
  }

  function confirmArchive() {
    if (!group) return;
    Alert.alert(
      `Archive ${group.name}?`,
      "Everyone in it keeps read-only access. No one can add expenses or payments to it again. Balances have to be settled first.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Archive",
          style: "destructive",
          onPress: async () => {
            if (inFlight.current) return;
            inFlight.current = true;
            setBusy("archive");
            setNotice(null);
            try {
              await archiveGroup(workspaceId, group.id);
              router.dismissTo({ pathname: "/workspaces/[workspaceId]", params: { workspaceId } });
            } catch (error) {
              fail(error);
            }
          },
        },
      ],
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Group settings" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {group && !manageable ? (
          <Text style={styles.muted}>
            {workspace?.status === "archived"
              ? "This workspace is archived, so it can't be changed."
              : group.status === "archived"
                ? "This group is archived, so it can't be changed."
                : "Only the group's managers can change it."}
          </Text>
        ) : null}
        {group && manageable ? (
          <>
            <Notice message={notice} />
            <PictureEditor
              target={{ kind: "group", workspaceId, groupId: group.id }}
              name={group.name}
              id={group.image_id}
              noun="picture"
              onChanged={query.reload}
            />
            <TextField
              label="Name"
              value={name}
              onChangeText={setName}
              error={errors.name}
              // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
              maxLength={GROUP_NAME_MAX * 2}
              editable={busy === null}
            />
            <TextField
              label="Description (optional)"
              value={description}
              onChangeText={setDescription}
              error={errors.description}
              maxLength={GROUP_DESCRIPTION_MAX * 2}
              editable={busy === null}
            />
            <Button
              title="Save changes"
              onPress={save}
              busy={busy === "save"}
              disabled={busy !== null}
            />
            <View style={styles.danger}>
              <Button
                title="Archive group"
                variant="danger"
                onPress={confirmArchive}
                busy={busy === "archive"}
                disabled={busy !== null}
              />
            </View>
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
