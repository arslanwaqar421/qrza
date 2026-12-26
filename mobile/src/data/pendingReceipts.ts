/**
 * A receipt picked while adding an expense, handed to the expense's own screen,
 * which uploads it: a file can only be attached to an expense that exists. Kept
 * in memory for the moment between the two screens.
 */

import type { LocalImage } from "../api/files";

const held = new Map<string, LocalImage>();

export const pendingReceipts = {
  hold(expenseId: string, image: LocalImage): void {
    held.set(expenseId, image);
  },
  /** The receipt for this expense, once. */
  take(expenseId: string): LocalImage | undefined {
    const image = held.get(expenseId);
    held.delete(expenseId);
    return image;
  },
};
