import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, AppState, StyleSheet, Text, View } from "react-native";

import { ApiError, messageFor, SignedOutError } from "../api/errors";
import type { RevealedAccount } from "../api/paymentAccounts";
import { confirmPassword } from "../auth/confirmPassword";
import { useSession } from "../auth/useSession";
import { copySensitive } from "../data/clipboard";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { TextField } from "./TextField";
import { colors, space } from "./theme";

/** How long a revealed number stays on screen before it is hidden again. */
export const REVEAL_SHOWN_MS = 60_000;

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

/**
 * "Show full number" for one payment account. The answer lives only in this
 * component's state: never stored or logged, and hidden again after a
 * minute, on "Hide", when the app goes to the background, or when the screen
 * goes away. Copying clears the
 * clipboard a minute later. The API limits reveals (reveal_rate_limited) and
 * its refusal is shown.
 *
 * `ownAccount` reveals need a recent sign-in: on reauthentication_required the
 * person confirms their password, which starts a fresh sign-in, and the reveal
 * is tried again.
 */
export function RevealNumber({
  reveal,
  label,
  ownAccount = false,
}: {
  reveal: () => Promise<RevealedAccount>;
  label: string;
  ownAccount?: boolean;
}) {
  const [revealed, setRevealed] = useState<RevealedAccount | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    if (revealed === null) return;
    const timer = setTimeout(() => setRevealed(null), REVEAL_SHOWN_MS);
    // Timers may pause in the background, so leaving the app hides it at once.
    const listener = AppState.addEventListener("change", (next) => {
      if (next === "background") setRevealed(null);
    });
    return () => {
      clearTimeout(timer);
      listener.remove();
    };
  }, [revealed]);

  async function show() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      setRevealed(await reveal());
      setNeedsPassword(false);
    } catch (error) {
      if (error instanceof SignedOutError) return;
      if (ownAccount && error instanceof ApiError && error.code === "reauthentication_required") {
        setNeedsPassword(true);
      } else {
        const message = messageFor(error);
        setNotice(message);
        announce(message);
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  async function copy(value: string, what: string) {
    try {
      await copySensitive(value);
      announce(`${what} copied. It is cleared from the clipboard in a minute.`);
    } catch {
      setNotice(`Couldn't copy the ${what.toLowerCase()}.`);
    }
  }

  if (revealed !== null) {
    return (
      <View style={styles.box} accessibilityLabel={`Full number of ${label}`}>
        <Text style={styles.label}>Account number</Text>
        <Text style={styles.value} selectable>
          {revealed.account_number}
        </Text>
        <Button
          title="Copy account number"
          variant="secondary"
          onPress={() => void copy(revealed.account_number, "Account number")}
        />
        {revealed.iban !== null ? (
          <>
            <Text style={styles.label}>IBAN</Text>
            <Text style={styles.value} selectable>
              {revealed.iban}
            </Text>
            <Button
              title="Copy IBAN"
              variant="secondary"
              onPress={() => void copy(revealed.iban ?? "", "IBAN")}
            />
          </>
        ) : null}
        <Notice message={notice} />
        <Button title="Hide" variant="secondary" onPress={() => setRevealed(null)} />
      </View>
    );
  }

  return (
    <View style={styles.box}>
      {needsPassword ? (
        <ConfirmPassword onConfirmed={show} onCancel={() => setNeedsPassword(false)} />
      ) : (
        <Button
          title={`Show full number of ${label}`}
          variant="secondary"
          onPress={() => void show()}
          busy={busy}
        />
      )}
      <Notice message={notice} />
    </View>
  );
}

/** Sign in again with the password, so the API sees a recent sign-in. */
function ConfirmPassword({
  onConfirmed,
  onCancel,
}: {
  onConfirmed: () => Promise<void>;
  onCancel: () => void;
}) {
  const state = useSession();
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Set at once, unlike state: a second press would sign in again, ending the
  // fresh sign-in, and spend another reveal.
  const inFlight = useRef(false);

  if (state.status !== "signedIn" || state.user.email === null) {
    return <Notice message="Sign out and sign in again to see the full number." />;
  }

  async function submit() {
    if (inFlight.current) return;
    if (password === "") {
      setNotice("Enter your password.");
      return;
    }
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await confirmPassword(password);
    } catch (error) {
      if (!(error instanceof SignedOutError)) {
        const message = messageFor(error);
        setNotice(message);
        announce(message);
      }
      inFlight.current = false;
      setBusy(false);
      return;
    }
    try {
      await onConfirmed();
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <View style={styles.box}>
      <Text style={styles.muted}>
        For your security, confirm your password to see the full number.
      </Text>
      <TextField
        label="Password"
        value={password}
        onChangeText={setPassword}
        secureTextEntry
        autoCapitalize="none"
        autoComplete="current-password"
        textContentType="password"
        editable={!busy}
      />
      <Notice message={notice} />
      <Button title="Confirm" onPress={() => void submit()} busy={busy} />
      <Button title="Cancel" variant="secondary" onPress={onCancel} disabled={busy} />
    </View>
  );
}

const styles = StyleSheet.create({
  box: { gap: space.xs },
  label: { fontSize: 13, color: colors.muted },
  value: { fontSize: 17, fontWeight: "600", color: colors.text, fontVariant: ["tabular-nums"] },
  muted: { fontSize: 14, color: colors.muted },
});
