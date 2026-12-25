import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { messageFor } from "../../../../../api/errors";
import { createGroup, GROUP_DESCRIPTION_MAX, GROUP_NAME_MAX } from "../../../../../api/groups";
import { descriptionError, nameError } from "../../../../../data/textRules";
import { Button } from "../../../../../ui/Button";
import { Notice } from "../../../../../ui/Notice";
import { Screen } from "../../../../../ui/Screen";
import { TextField } from "../../../../../ui/TextField";
import { makeStyles } from "../../../../../ui/theme";

export default function NewGroup() {
  const styles = useStyles();
  const router = useRouter();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [errors, setErrors] = useState<{ name?: string; description?: string }>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function submit() {
    if (inFlight.current) return;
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
    inFlight.current = true;
    setBusy(true);
    try {
      const created = await createGroup(workspaceId, {
        name: name.trim(),
        description: description.trim() || null,
      });
      router.replace({
        pathname: "/workspaces/[workspaceId]/groups/[groupId]",
        params: { workspaceId, groupId: created.id },
      });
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
      <Stack.Screen options={{ title: "New group" }} />
      <Text style={styles.muted}>
        A group is the people who share a set of expenses, like a trip or a flat. You can add people
        once it exists.
      </Text>
      <Notice message={notice} />
      <TextField
        label="Name"
        value={name}
        onChangeText={setName}
        error={errors.name}
        // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
        maxLength={GROUP_NAME_MAX * 2}
        editable={!busy}
      />
      <TextField
        label="Description (optional)"
        value={description}
        onChangeText={setDescription}
        error={errors.description}
        maxLength={GROUP_DESCRIPTION_MAX * 2}
        editable={!busy}
      />
      <Button title="Create group" onPress={submit} busy={busy} disabled={busy} />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
