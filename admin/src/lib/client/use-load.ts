"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "./api";

export type Load<T> =
  | { state: "loading" }
  | { state: "ready"; data: T }
  | { state: "failed"; error: unknown };

/** GET an API path when ``path`` changes; ``reload`` fetches it again. Null path skips. */
export function useLoad<T>(path: string | null): { load: Load<T>; reload: () => void } {
  const [load, setLoad] = useState<Load<T>>({ state: "loading" });
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((r) => r + 1), []);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => {
        if (!cancelled) setLoad({ state: "ready", data });
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoad({ state: "failed", error });
      });
    return () => {
      cancelled = true;
    };
  }, [path, round]);

  return { load, reload };
}
