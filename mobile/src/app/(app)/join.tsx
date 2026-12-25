import { Stack, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text } from "react-native";

import { messageFor } from "../../api/errors";
import { acceptInvitation, inviteCodeFrom } from "../../api/members";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { TextField } from "../../ui/TextField";
import { makeStyles } from "../../ui/theme";

export default function Join() {
  const styles = useStyles();
  const router = useRouter();
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<string | undefined>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function join() {
    if (inFlight.current) return;
    setNotice(null);
    const code = inviteCodeFrom(text);
    const found = code ? undefined : "Paste the invitation code you were sent.";
    setProblem(found);
    if (!code) {
      AccessibilityInfo.announceForAccessibility(found as string);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      const workspace = await acceptInvitation(code);
      router.replace({
        pathname: "/workspaces/[workspaceId]",
        params: { workspaceId: workspace.id },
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
      <Stack.Screen options={{ title: "Join a workspace" }} />
      <Text style={styles.muted}>
        Enter the invitation code someone shared with you. You can paste their whole message.
      </Text>
      <Notice message={notice} />
      <TextField
        label="Invitation code"
        value={text}
        onChangeText={setText}
        error={problem}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="off"
        maxLength={2000}
        multiline
        editable={!busy}
      />
      <Button title="Join" onPress={join} busy={busy} disabled={busy} />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
