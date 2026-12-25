import { Stack } from "expo-router";
import { useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { failedFields, messageFor, SignedOutError } from "../../api/errors";
import { getProfile, LOCALE_OPTIONS, type ProfileChanges, updateProfile } from "../../api/profile";
import type { Locale, Profile } from "../../api/types";
import { session } from "../../auth/session";
import { DISPLAY_NAME_MAX, displayNameError } from "../../auth/validation";
import { phoneError, toE164 } from "../../data/phone";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Choice } from "../../ui/Choice";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { PictureEditor } from "../../ui/PictureEditor";
import { Screen } from "../../ui/Screen";
import { TextField } from "../../ui/TextField";
import { makeStyles, radius, space } from "../../ui/theme";

/** The signed-in person's own profile: name, an unverified phone, and language. */
export default function ProfileScreen() {
  const query = useQuery(getProfile);
  const profile = query.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: "Profile" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={profile !== undefined}
        onRetry={query.reload}
      >
        {/* A new answer (after saving, or coming back) starts the form again from it. */}
        {profile ? <ProfileForm key={profile.updated_at} profile={profile} /> : null}
      </Loadable>
    </Screen>
  );
}

type Errors = { name?: string; phone?: string };

function ProfileForm({ profile: loaded }: { profile: Profile }) {
  const styles = useStyles();
  // What the API last said, so each save sends only what differs from it.
  const [profile, setProfile] = useState(loaded);
  const [name, setName] = useState(profile.display_name);
  const [phone, setPhone] = useState(profile.phone_e164 ?? "");
  const [locale, setLocale] = useState<Locale>(profile.locale === "ur" ? "ur" : "en");
  const [errors, setErrors] = useState<Errors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function save() {
    if (inFlight.current) return;
    const found: Errors = { name: displayNameError(name), phone: phoneError(phone) };
    setErrors(found);
    setNotice(null);
    setSaved(false);
    const firstError = found.name ?? found.phone;
    if (firstError) {
      AccessibilityInfo.announceForAccessibility(firstError);
      return;
    }
    // Only what changed: the API refuses an empty edit, and phone changes have their own limit.
    const changes: ProfileChanges = {};
    const cleanName = name.trim();
    const cleanPhone = toE164(phone);
    if (cleanName !== profile.display_name) changes.display_name = cleanName;
    if (cleanPhone !== profile.phone_e164) changes.phone_e164 = cleanPhone;
    if (locale !== profile.locale) changes.locale = locale;
    if (Object.keys(changes).length === 0) {
      setSaved(true);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      setProfile(await updateProfile(changes));
      setSaved(true);
      AccessibilityInfo.announceForAccessibility("Profile saved");
    } catch (error) {
      if (error instanceof SignedOutError) return;
      const failed = failedFields(error);
      if (failed.includes("phone_e164")) {
        setErrors({ phone: "Enter the number with its country code, like +923001234567." });
      }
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
      <PictureEditor
        target={{ kind: "avatar" }}
        name={profile.display_name}
        id={profile.avatar_id}
        noun="photo"
        hint="People you share a workspace or group with see it beside your name."
        onChanged={(id) => {
          const updated = { ...profile, avatar_id: id };
          setProfile(updated);
          session.acceptProfile(updated);
        }}
      />
      <View style={styles.card}>
        <Text style={styles.label}>Email</Text>
        <Text style={styles.value}>
          {profile.email
            ? `${profile.email}${profile.email_verified_at ? " (verified)" : " (not verified yet)"}`
            : "None"}
        </Text>
      </View>
      <Notice message={notice} />
      {saved ? (
        <Text style={styles.ok} accessibilityLiveRegion="polite">
          Saved.
        </Text>
      ) : null}
      <TextField
        label="Display name"
        value={name}
        onChangeText={setName}
        error={errors.name}
        autoComplete="name"
        textContentType="name"
        maxLength={DISPLAY_NAME_MAX * 2}
        editable={!busy}
      />
      <TextField
        label="Phone (optional)"
        value={phone}
        onChangeText={setPhone}
        error={errors.phone}
        keyboardType="phone-pad"
        autoComplete="tel"
        textContentType="telephoneNumber"
        placeholder="+923001234567"
        maxLength={20}
        editable={!busy}
      />
      <Text style={styles.muted}>
        {"Not verified. It's only shown on your profile; QRZA doesn't use it to sign you in or message you. Leave it empty to remove it."}
      </Text>
      <Choice
        label="Language"
        options={LOCALE_OPTIONS}
        value={locale}
        onChange={setLocale}
        disabled={busy}
      />
      <Button title="Save profile" onPress={() => void save()} busy={busy} />
    </>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    gap: space.xs,
    padding: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  label: { fontSize: 14, fontWeight: "600", color: colors.text },
  value: { fontSize: 15, color: colors.text },
  muted: { fontSize: 13, color: colors.muted },
  ok: { fontSize: 14, color: colors.primary },
}));
