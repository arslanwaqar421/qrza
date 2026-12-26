import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Platform, Share, StyleSheet, Text, View } from "react-native";

import { messageFor } from "../../../../../api/errors";
import {
  canInvite,
  createInvitation,
  createInvitationLink,
  EXPIRY_OPTIONS,
  type GrantableRole,
  grantableRoles,
  type Uses,
  USES_OPTIONS,
} from "../../../../../api/members";
import { getWorkspace, ROLE_LABELS } from "../../../../../api/workspaces";
import { EMAIL_MAX, emailError, normaliseEmail } from "../../../../../auth/validation";
import { useQuery } from "../../../../../data/useQuery";
import { invitationLink } from "../../../../../links/inviteLink";
import { Button } from "../../../../../ui/Button";
import { Choice } from "../../../../../ui/Choice";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Screen } from "../../../../../ui/Screen";
import { TextField } from "../../../../../ui/TextField";
import { colors, space } from "../../../../../ui/theme";

type Kind = "link" | "email";
type Expiry = (typeof EXPIRY_OPTIONS)[number]["value"];

const KIND_OPTIONS = [
  { value: "link", label: "Share a code" },
  { value: "email", label: "One person by email" },
] as const;

/** The invitation's own wording for a missing email; the rest is shared. */
function inviteeEmailError(value: string): string | undefined {
  return value.trim() ? emailError(value) : "Enter their email address.";
}

export default function NewInvitation() {
  const router = useRouter();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback((signal: AbortSignal) => getWorkspace(workspaceId, signal), [workspaceId]);
  const query = useQuery(load);
  const workspace = query.data;

  const [kind, setKind] = useState<Kind>("link");
  const [email, setEmail] = useState("");
  // Member is a role both Owners and Admins can give.
  const [role, setRole] = useState<GrantableRole>("member");
  const [expiry, setExpiry] = useState<Expiry>("7");
  // A shared code lets one person in unless they choose more.
  const [uses, setUses] = useState<Uses>("1");
  const [emailProblem, setEmailProblem] = useState<string | undefined>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The code is shown once; it lives only in this screen's state.
  const [code, setCode] = useState<string | null>(null);
  const inFlight = useRef(false);

  // Admin is offered only to one person by email, never to a shared code.
  const roles = (workspace ? grantableRoles(workspace.role) : []).filter(
    (value) => kind === "email" || value !== "admin",
  );
  const roleOptions = roles.map((value) => ({ value, label: ROLE_LABELS[value] }));

  function chooseKind(next: Kind) {
    setKind(next);
    if (next === "link" && role === "admin") setRole("member");
  }

  async function create() {
    if (!workspace || inFlight.current) return;
    setNotice(null);
    const problem = kind === "email" ? inviteeEmailError(email) : undefined;
    setEmailProblem(problem);
    if (problem) {
      AccessibilityInfo.announceForAccessibility(problem);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    const expires_in_days = Number(expiry);
    try {
      // A shareable link has its own endpoint; an email invitation is for one person.
      const created =
        kind === "email"
          ? await createInvitation(workspace.id, {
              kind,
              email: normaliseEmail(email),
              role,
              expires_in_days,
            })
          : await createInvitationLink(
              workspace.id,
              uses === "none" ? { role, expires_in_days } : { role, expires_in_days, max_uses: Number(uses) },
            );
      setCode(created.token);
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      inFlight.current = false;
    } finally {
      setBusy(false);
    }
  }

  const link = code ? invitationLink(code) : null;

  async function share() {
    if (!code || !workspace) return;
    const join = `tap "Join with a code" and enter: ${code}`;
    try {
      await Share.share({
        message: link
          ? `Join ${workspace.name} on QRZA: ${link}\nOr in the app, ${join}`
          : `Join ${workspace.name} on QRZA. In the app, ${join}`,
      });
    } catch {
      // Closing the share sheet is not an error worth showing.
    }
  }

  if (code && workspace) {
    return (
      <Screen>
        <Stack.Screen options={{ title: "Invitation ready" }} />
        <Text style={styles.title}>
          {kind === "email" ? "Invitation sent" : link ? "Share this invitation" : "Share this code"}
        </Text>
        <Text style={styles.muted}>
          {kind === "email"
            ? "We've emailed this invitation. You can also share it yourself. It only works when they sign in with that email."
            : "Anyone with this code can join until it expires, so share it only with people you mean to invite."}
          {" It's shown only once."}
        </Text>
        <View style={styles.codeBox}>
          <Text style={styles.code} selectable accessibilityLabel={`Invitation code ${code}`}>
            {code}
          </Text>
        </View>
        {link ? (
          <Text style={styles.muted}>
            {"The message also has a link that shows the invitation, to join or decline."}
          </Text>
        ) : null}
        <Button title={link ? "Share invitation" : "Share code"} onPress={share} />
        <Button title="Done" variant="secondary" onPress={() => router.back()} />
      </Screen>
    );
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "New invitation" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={workspace !== undefined}
        onRetry={query.reload}
      >
        {workspace && !canInvite(workspace) ? (
          <Text style={styles.muted}>{"You can't invite people to this workspace."}</Text>
        ) : null}
        {workspace && canInvite(workspace) ? (
          <>
            <Notice message={notice} />
            <Choice
              label="Invite"
              options={KIND_OPTIONS}
              value={kind}
              onChange={chooseKind}
              disabled={busy}
            />
            {kind === "email" ? (
              <TextField
                label="Email"
                value={email}
                onChangeText={setEmail}
                error={emailProblem}
                keyboardType="email-address"
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="off"
                maxLength={EMAIL_MAX}
                editable={!busy}
              />
            ) : null}
            <Choice
              label="Role"
              options={roleOptions}
              value={role}
              onChange={setRole}
              disabled={busy}
            />
            {kind === "link" ? (
              <Choice
                label="Uses"
                options={USES_OPTIONS}
                value={uses}
                onChange={setUses}
                disabled={busy}
              />
            ) : null}
            <Choice
              label="Expires after"
              options={EXPIRY_OPTIONS}
              value={expiry}
              onChange={setExpiry}
              disabled={busy}
            />
            <Button title="Create invitation" onPress={create} busy={busy} disabled={busy} />
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 22, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  codeBox: {
    padding: space.md,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  code: { fontSize: 16, fontFamily: Platform.select({ ios: "Menlo", default: "monospace" }), color: colors.text },
});
