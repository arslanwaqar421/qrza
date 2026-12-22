/**
 * Copying a full account number or IBAN. The clipboard is cleared again a
 * minute later (API spec 10), whatever screen is open by then. The value is
 * never read back: reading the clipboard would show a paste prompt, so a later
 * copy from another app within that minute is cleared too. While the app is
 * in the background the timer may only run once it comes back.
 */

import * as Clipboard from "expo-clipboard";

export const CLEAR_CLIPBOARD_MS = 60_000;

let clearing: ReturnType<typeof setTimeout> | null = null;

export async function copySensitive(value: string): Promise<void> {
  await Clipboard.setStringAsync(value);
  if (clearing !== null) clearTimeout(clearing);
  clearing = setTimeout(() => {
    clearing = null;
    void Clipboard.setStringAsync("").catch(() => undefined);
  }, CLEAR_CLIPBOARD_MS);
}
