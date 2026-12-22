/**
 * Copying a full account number or IBAN. The system is asked to keep the copy
 * on this phone (no Universal Clipboard on iOS), to treat it as sensitive (no
 * preview on Android 13+), and on iOS to drop it after a minute (API spec 10),
 * which holds even if QRZA is closed meanwhile. A timer also clears it a
 * minute later, wherever the app is by then. The value is never read back:
 * reading the clipboard would show a paste prompt, so a later copy from
 * another app within that minute is cleared too. While the app is in the
 * background the timer may only run once it comes back.
 */

import * as Clipboard from "expo-clipboard";

export const CLEAR_CLIPBOARD_MS = 60_000;

let clearing: ReturnType<typeof setTimeout> | null = null;

export async function copySensitive(value: string): Promise<void> {
  await Clipboard.setStringAsync(value, {
    android: { isSensitive: true },
    ios: { localOnly: true, expiresAt: new Date(Date.now() + CLEAR_CLIPBOARD_MS) },
  });
  if (clearing !== null) clearTimeout(clearing);
  clearing = setTimeout(() => {
    clearing = null;
    void Clipboard.setStringAsync("").catch(() => undefined);
  }, CLEAR_CLIPBOARD_MS);
}
