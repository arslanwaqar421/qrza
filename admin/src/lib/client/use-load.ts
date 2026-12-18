"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "./api";

export type Load<T> =
  | { state: "loading" }
  | { state: "ready"; data: T }
  | { state: "failed"; error: unknown };

const LOADING = { state: "loading" } as const;

/**
 * GET an API path when ``path`` changes; ``reload`` fetches it again. Null path
 * skips. A new path shows "loading" until its own answer arrives, never the old
 * path's data; a reload keeps showing the current data until the new answer.
 */
export function useLoad<T>(path: string | null): { load: Load<T>; reload: () => void } {
  const [result, setResult] = useState<{ path: string; load: Load<T> } | null>(null);
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((r) => r + 1), []);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => {
        if (!cancelled) setResult({ path, load: { state: "ready", data } });
      })
      .catch((error: unknown) => {
        if (!cancelled) setResult({ path, load: { state: "failed", error } });
      });
    return () => {
      cancelled = true;
    };
  }, [path, round]);

  return { load: result !== null && result.path === path ? result.load : LOADING, reload };
}
