"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "./api";

export type Load<T> =
  | { state: "loading" }
  | { state: "ready"; data: T }
  | { state: "failed"; error: unknown };

const LOADING = { state: "loading" } as const;

/**
 * GET an API path when ``path`` (or ``refreshKey``) changes; ``reload`` fetches
 * it again. A null path skips the call. A new path or key shows "loading" until
 * its own answer arrives, never the previous answer; a reload keeps showing the
 * current data until the new answer.
 */
export function useLoad<T>(
  path: string | null,
  refreshKey: unknown = null,
): { load: Load<T>; reload: () => void } {
  const [result, setResult] = useState<{ path: string; refreshKey: unknown; load: Load<T> } | null>(null);
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((r) => r + 1), []);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => {
        if (!cancelled) setResult({ path, refreshKey, load: { state: "ready", data } });
      })
      .catch((error: unknown) => {
        if (!cancelled) setResult({ path, refreshKey, load: { state: "failed", error } });
      });
    return () => {
      cancelled = true;
    };
  }, [path, round, refreshKey]);

  const fresh = result !== null && result.path === path && Object.is(result.refreshKey, refreshKey);
  return { load: fresh && result !== null ? result.load : LOADING, reload };
}
