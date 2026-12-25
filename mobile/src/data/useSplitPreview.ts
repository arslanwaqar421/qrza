import { useCallback, useEffect, useRef, useState } from "react";

import { AbortedError, messageFor } from "../api/errors";
import { type LedgerInput, previewSplit, type SplitPreview } from "../api/expenses";

/** How long the money part of the form stays as it is before its shares are asked for. */
const SETTLE_MS = 350;

type Answer = { key: string; result?: SplitPreview; problem?: string };

/**
 * Each person's share as the server works it out, asked for by itself whenever
 * the money part of the form changes. `ledger` is null while that part isn't
 * right yet; shares of an earlier form are never given for a later one.
 */
export function useSplitPreview(
  workspaceId: string,
  groupId: string,
  ledger: LedgerInput | null,
): {
  shares: SplitPreview | null;
  problem: string | null;
  /** The shares of the form as it is now, waiting for them if need be. */
  settle: () => Promise<SplitPreview>;
} {
  const key = ledger ? JSON.stringify(ledger) : null;
  const [answer, setAnswer] = useState<Answer | null>(null);
  const running = useRef<{
    key: string;
    controller: AbortController;
    reply: Promise<SplitPreview>;
  } | null>(null);

  const ask = useCallback(
    (wanted: string): Promise<SplitPreview> => {
      if (running.current?.key === wanted) return running.current.reply;
      running.current?.controller.abort();
      const controller = new AbortController();
      const body = JSON.parse(wanted) as LedgerInput;
      const reply = previewSplit(workspaceId, groupId, body, controller.signal)
        .then((result) => {
          if (controller.signal.aborted) throw new AbortedError();
          setAnswer({ key: wanted, result });
          return result;
        })
        .catch((error: unknown) => {
          if (controller.signal.aborted) throw new AbortedError();
          if (!(error instanceof AbortedError)) {
            setAnswer({ key: wanted, problem: messageFor(error) });
          }
          throw error;
        })
        .finally(() => {
          if (running.current?.controller === controller) running.current = null;
        });
      running.current = { key: wanted, controller, reply };
      return reply;
    },
    [workspaceId, groupId],
  );

  useEffect(() => {
    if (key === null) return;
    // The problem is kept with the answer, and shown from there.
    const timer = setTimeout(() => void ask(key).catch(() => undefined), SETTLE_MS);
    return () => {
      clearTimeout(timer);
      // The form changed, or the screen is going away.
      running.current?.controller.abort();
      running.current = null;
    };
  }, [key, ask]);

  const current = answer !== null && answer.key === key ? answer : null;
  return {
    shares: current?.result ?? null,
    problem: current?.problem ?? null,
    settle: async () => {
      if (current?.result) return current.result;
      if (key === null) throw new Error("no_ledger");
      return ask(key);
    },
  };
}
