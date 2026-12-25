"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { PictureEditor } from "@/components/picture";
import { api, changePassword, type Locale, type Profile } from "@/lib/client/api";
import { AVATAR_PATH, setAvatar } from "@/lib/client/files";
import { PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH } from "@/lib/client/passwords";
import { useSetAccount } from "@/lib/client/session";
import { useLoad } from "@/lib/client/use-load";

import { DeactivateAccount } from "./deactivate-account";
import { DeleteAccount } from "./delete-account";
import { Devices } from "./devices";
import { GoogleLink } from "./google-link";
import { NotificationPreferences } from "./notification-preferences";
import { PaymentAccounts } from "./payment-accounts";

const LOCALE_LABEL: Record<Locale, string> = { en: "English", ur: "اردو (Urdu)" };

/** E.164, as the API checks it: a plus, then 8 to 15 digits not starting with 0. */
const E164 = /^\+[1-9][0-9]{7,14}$/;

/** The signed-in user's own account: profile, password, Google sign-in, devices, notifications, payment accounts and leaving QRZA. */
export default function AccountPage() {
  const { load, reload } = useLoad<Profile>("/me");
  return (
    <section className="stack">
      <p>
        <Link href="/">All workspaces</Link>
      </p>
      <h1>Your account</h1>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <>
          <ProfilePhoto profile={load.data} onSaved={reload} />
          <ProfileForm profile={load.data} onSaved={reload} />
        </>
      )}
      <ChangePassword />
      <GoogleLink />
      <Devices />
      <NotificationPreferences />
      <PaymentAccounts />
      <DeactivateAccount />
      <DeleteAccount />
    </section>
  );
}

function ProfilePhoto({ profile, onSaved }: { profile: Profile; onSaved: () => void }) {
  const setAccount = useSetAccount();
  return (
    <PictureEditor
      noun="photo"
      hint="People you share a workspace or group with see it beside your name."
      name={profile.display_name}
      id={profile.avatar_id}
      kind="person"
      path={AVATAR_PATH}
      onSet={setAvatar}
      onChanged={(id) => {
        setAccount({ ...profile, avatar_id: id });
        onSaved();
      }}
    />
  );
}

function ProfileForm({ profile, onSaved }: { profile: Profile; onSaved: () => void }) {
  const setAccount = useSetAccount();
  const [error, setError] = useState<unknown>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const displayName = String(form.get("display_name") ?? "").trim();
    const phone = String(form.get("phone_e164") ?? "").replace(/[\s-]/g, "");
    const locale = String(form.get("locale") ?? profile.locale) as Locale;
    setSaved(false);
    setError(null);
    if (displayName === "") {
      setProblem("Enter a display name.");
      return;
    }
    if (phone !== "" && !E164.test(phone)) {
      setProblem("Enter the phone number with its country code, for example +923001234567.");
      return;
    }
    setProblem(null);
    const next = { display_name: displayName, phone_e164: phone === "" ? null : phone, locale };
    // Send only what changed: the API refuses an empty edit, and phone changes have their own limit.
    const changes = Object.fromEntries(
      Object.entries(next).filter(([key, value]) => profile[key as keyof typeof next] !== value),
    );
    if (Object.keys(changes).length === 0) return;
    setBusy(true);
    try {
      const updated = await api<Profile>("/me", { method: "PATCH", body: changes });
      setAccount(updated);
      setSaved(true);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label="Profile">
      <h2>Profile</h2>
      <dl className="facts">
        <dt>Email</dt>
        <dd>
          {profile.email ?? "None"}
          {profile.email && (profile.email_verified_at ? " (verified)" : " (not verified yet)")}
        </dd>
      </dl>
      <label>
        Display name
        <input name="display_name" required maxLength={60} defaultValue={profile.display_name} />
      </label>
      <label>
        Phone (optional)
        <input
          name="phone_e164"
          type="tel"
          inputMode="tel"
          autoComplete="tel"
          maxLength={20}
          placeholder="+923001234567"
          defaultValue={profile.phone_e164 ?? ""}
        />
        <span className="muted">
          Not verified. It is only shown on your profile; QRZA doesn&apos;t use it to sign you in or send you messages.
          Leave it empty to remove it.
        </span>
      </label>
      <label>
        Language
        <select name="locale" defaultValue={profile.locale}>
          {(Object.keys(LOCALE_LABEL) as Locale[]).map((code) => (
            <option key={code} value={code}>
              {LOCALE_LABEL[code]}
            </option>
          ))}
        </select>
      </label>
      {problem && (
        <p role="alert" className="fail">
          {problem}
        </p>
      )}
      {error !== null && <ErrorText error={error} />}
      {saved && (
        <p role="status" className="ok">
          Saved.
        </p>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Saving…" : "Save profile"}
      </button>
    </form>
  );
}

function ChangePassword() {
  const [error, setError] = useState<unknown>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const current = String(form.get("current_password") ?? "");
    const next = String(form.get("new_password") ?? "");
    const confirm = String(form.get("confirm_password") ?? "");
    setDone(false);
    setError(null);
    if (next.length < PASSWORD_MIN_LENGTH) {
      setProblem(`The new password needs at least ${PASSWORD_MIN_LENGTH} characters.`);
      return;
    }
    if (next !== confirm) {
      setProblem("The new passwords don't match.");
      return;
    }
    if (next === current) {
      setProblem("Choose a new password that is different from the current one.");
      return;
    }
    setProblem(null);
    setBusy(true);
    try {
      await changePassword(current, next);
      formElement.reset();
      setDone(true);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label="Change password">
      <h2>Change password</h2>
      <p className="muted">Changing your password signs you out on every other device and browser.</p>
      <label>
        Current password
        <input
          name="current_password"
          type="password"
          required
          autoComplete="current-password"
          maxLength={PASSWORD_MAX_LENGTH}
        />
      </label>
      <label>
        New password
        <input
          name="new_password"
          type="password"
          required
          autoComplete="new-password"
          minLength={PASSWORD_MIN_LENGTH}
          maxLength={PASSWORD_MAX_LENGTH}
        />
      </label>
      <label>
        Repeat the new password
        <input
          name="confirm_password"
          type="password"
          required
          autoComplete="new-password"
          minLength={PASSWORD_MIN_LENGTH}
          maxLength={PASSWORD_MAX_LENGTH}
        />
      </label>
      {problem && (
        <p role="alert" className="fail">
          {problem}
        </p>
      )}
      {error !== null && <ErrorText error={error} />}
      {done && (
        <p role="status" className="ok">
          Password changed. You&apos;ve been signed out everywhere else; this browser stays signed in.
        </p>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Changing…" : "Change password"}
      </button>
    </form>
  );
}
