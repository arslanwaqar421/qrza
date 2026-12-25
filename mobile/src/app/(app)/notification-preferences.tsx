import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Switch, Text, View } from "react-native";

import { messageFor, SignedOutError } from "../../api/errors";
import {
  getNotificationPreferences,
  type NotificationPreference,
  saveNotificationPreferences,
} from "../../api/notifications";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { Screen } from "../../ui/Screen";
import { makeStyles, radius, space } from "../../ui/theme";

const NAMES: Record<string, string> = {
  expense_added: "Expense added",
  expense_changed: "Expense changed",
  comment: "New comment",
  settlement_pending: "Payment to confirm",
  settlement_confirmed: "Payment confirmed",
  settlement_rejected: "Payment rejected",
  invitation: "Invitation",
  role_changed: "Role changed",
  ownership_transfer: "Ownership transfer",
  security: "Security alert",
  recurring_failed: "Recurring expense failed",
};

/** A readable name; a type this app doesn't know is made from its code. */
function nameOf(category: string): string {
  const known = NAMES[category];
  if (known) return known;
  const words = category.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Other";
}

/** Which notification types reach this person by push and by email. */
export default function NotificationPreferencesScreen() {
  const query = useQuery(getNotificationPreferences);
  const loaded = query.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: "Notification settings" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={loaded !== undefined}
        onRetry={query.reload}
      >
        {loaded ? <PreferencesForm loaded={loaded.items} /> : null}
      </Loadable>
    </Screen>
  );
}

type Channel = "push" | "email";

function sameChannels(a: NotificationPreference, b: NotificationPreference): boolean {
  return a.channels.push === b.channels.push && a.channels.email === b.channels.email;
}

function PreferencesForm({ loaded }: { loaded: NotificationPreference[] }) {
  const styles = useStyles();
  // What the API last said; `draft` is what is on screen. A refetch on focus
  // gives `loaded` a new identity but must not discard unsaved choices, so the
  // first answer is kept and only a save replaces it.
  const [saved, setSaved] = useState(loaded);
  const [draft, setDraft] = useState(loaded);
  const [notice, setNotice] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  const changed = draft.some((row, i) => !sameChannels(row, saved[i]));

  function toggle(category: string, channel: Channel, value: boolean) {
    setDone(false);
    setDraft((rows) =>
      rows.map((row) =>
        row.category === category && !row.mandatory
          ? { ...row, channels: { ...row.channels, [channel]: value } }
          : row,
      ),
    );
  }

  async function save() {
    if (inFlight.current || !changed) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    setDone(false);
    try {
      const result = await saveNotificationPreferences(
        draft.map(({ category, channels }) => ({ category, channels })),
      );
      setSaved(result.items);
      setDraft(result.items);
      setDone(true);
      AccessibilityInfo.announceForAccessibility("Notification settings saved");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <Text style={styles.muted}>
        {"Push notifications also have to be allowed for QRZA in this phone's settings."}
      </Text>
      <Notice message={notice} />
      {done ? (
        <Text style={styles.ok} accessibilityLiveRegion="polite">
          Notification settings saved
        </Text>
      ) : null}
      {draft.map((row) => {
        const name = nameOf(row.category);
        const locked = row.mandatory || busy;
        return (
          <View key={row.category} style={styles.card}>
            <Text style={styles.name}>{name}</Text>
            {row.mandatory ? <Text style={styles.muted}>Always on</Text> : null}
            <ChannelSwitch
              label="Push"
              name={name}
              value={row.mandatory ? true : row.channels.push}
              disabled={locked}
              onChange={(value) => toggle(row.category, "push", value)}
            />
            <ChannelSwitch
              label="Email"
              name={name}
              value={row.mandatory ? true : row.channels.email}
              disabled={locked}
              onChange={(value) => toggle(row.category, "email", value)}
            />
          </View>
        );
      })}
      <Button
        title="Save"
        onPress={() => void save()}
        busy={busy}
        disabled={!changed || busy}
      />
    </>
  );
}

function ChannelSwitch(props: {
  label: string;
  name: string;
  value: boolean;
  disabled: boolean;
  onChange: (value: boolean) => void;
}) {
  const styles = useStyles();
  const { label, name, value, disabled, onChange } = props;
  return (
    <View style={styles.row}>
      <Text style={styles.label}>{label}</Text>
      <Switch
        value={value}
        disabled={disabled}
        onValueChange={onChange}
        accessibilityLabel={`${name}, ${label.toLowerCase()}`}
        accessibilityState={{ checked: value, disabled }}
      />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    gap: space.xs,
    padding: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  row: { minHeight: 44, flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  label: { fontSize: 15, color: colors.text },
  muted: { fontSize: 13, color: colors.muted },
  ok: { fontSize: 14, color: colors.primary },
}));
