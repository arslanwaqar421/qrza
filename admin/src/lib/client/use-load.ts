"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "./api";

export type Load<T> =
  | { state: "loading" }
  | { state: "ready"; data: T }
  | { state: "failed"; error: unknown };

const LOADING = { state: "loading" } as const;

/** One more than the answers counted so far. */
function count(prev: { answers: number } | null): number {
  return (prev?.answers ?? 0) + 1;
}

/**
 * GET an API path when ``path`` (or ``refreshKey``) changes; ``reload`` fetches
 * it again. A null path skips the call. A new path or key shows "loading" until
 * its own answer arrives, never the previous answer; a reload keeps showing the
 * current data until the new answer. ``answers`` counts the answers received,
 * one more for each fetch (a reload, or the effect running again when a hidden
 * Activity is shown), so a caller can key state to the latest read.
 */
export function useLoad<T>(
  path: string | null,
  refreshKey: unknown = null,
): { load: Load<T>; reload: () => void; answers: number } {
  return useRead<T>(path, refreshKey, api as (path: string) => Promise<T>);
}

/** ``useLoad`` with its own ``read`` of the path; ``read`` must not change between renders. */
export function useRead<T>(
  path: string | null,
  refreshKey: unknown,
  read: (path: string) => Promise<T>,
): { load: Load<T>; reload: () => void; answers: number } {
  const [result, setResult] = useState<{ path: string; refreshKey: unknown; load: Load<T>; answers: number } | null>(
    null,
  );
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((r) => r + 1), []);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    read(path)
      .then((data) => {
        if (!cancelled) setResult((prev) => ({ path, refreshKey, load: { state: "ready", data }, answers: count(prev) }));
      })
      .catch((error: unknown) => {
        if (!cancelled) setResult((prev) => ({ path, refreshKey, load: { state: "failed", error }, answers: count(prev) }));
      });
    return () => {
      cancelled = true;
    };
  }, [path, round, refreshKey, read]);

  const fresh = result !== null && result.path === path && Object.is(result.refreshKey, refreshKey);
  return { load: fresh && result !== null ? result.load : LOADING, reload, answers: result?.answers ?? 0 };
}
