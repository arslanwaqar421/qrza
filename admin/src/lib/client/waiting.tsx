"use client";

import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";

import { api } from "./api";
import { dialogs } from "./dialogs";
import { formatAmount } from "./money";
import type { Settlement } from "./types";
import { useCursorList, type CursorList } from "./use-cursor-list";
import { useWorkspace } from "./workspace";

/** The longest note the API takes (settlements schemas.py). */
const NOTE_MAX = 500;

const WaitingContext = createContext<CursorList<Settlement> | null>(null);

/**
 * Reads the payments waiting for the signed-in user to confirm, across the
 * workspace's groups, and again on every page change: the menu shows how many,
 * the home page lists them.
 */
export function WaitingProvider({ children }: { children: ReactNode }) {
  const { workspace } = useWorkspace();
  const pathname = usePathname();
  const list = useCursorList<Settlement>(
    `/workspaces/${workspace.id}/settlements?status=pending&role=recipient&limit=100`,
  );
  const { reload } = list;
  const shownFor = useRef(pathname);
  useEffect(() => {
    if (shownFor.current === pathname) return;
    shownFor.current = pathname;
    reload();
  }, [pathname, reload]);
  return <WaitingContext.Provider value={list}>{children}</WaitingContext.Provider>;
}

/** The payments waiting for the user, or null where nobody reads them: a guest's pages. */
export function useWaiting(): CursorList<Settlement> | null {
  return useContext(WaitingContext);
}

/** How many wait, as the menu shows it: nothing at zero, "+" when there are more than one page. */
export function waitingText(list: CursorList<Settlement> | null): string | null {
  if (!list || list.items.length === 0) return null;
  return `${list.items.length}${list.next === null ? "" : "+"}`;
}

export function settlementText(settlement: Settlement): string {
  return `${settlement.amount.currency} ${formatAmount(settlement.amount.amount)?.text ?? "?"}`;
}

/** Asks whether to say a payment never came, and why. Null when they chose not to. */
export function askWhyRejected(settlement: Settlement): Promise<string | null> {
  const payer = settlement.payer.display_name ?? "the person who paid";
  return dialogs.prompt({
    title: "Payment not received?",
    text: `We will tell ${payer}. The debt stays open, without the ${settlementText(settlement)}.`,
    note: { label: "Why? (optional)", maxLength: NOTE_MAX },
    action: "Not received",
    stop: true,
  });
}

/** Confirms, rejects or cancels a pending payment. The API decides who may. */
export function answerSettlement(
  workspaceId: string,
  settlement: Settlement,
  action: "confirm" | "reject" | "cancel",
  note = "",
): Promise<Settlement> {
  return api<Settlement>(`/workspaces/${workspaceId}/settlements/${settlement.id}/${action}`, {
    method: "POST",
    body: note ? { note } : undefined,
  });
}
