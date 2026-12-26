import { useCallback, useState } from "react";

import { AbortedError, SignedOutError } from "../api/errors";
import { useScreenFocus } from "./useScreenFocus";

export type Query<T> = {
  data: T | undefined;
  error: unknown;
  loading: boolean;
  reload: () => void;
};

/**
 * Load data for a screen, again each time the screen comes back into view
 * (for example after editing on the next screen). A load still running when
 * the screen leaves is cancelled. A sign-out is not shown as an error: the
 * router moves away by itself. Pass a stable `load` (a module function or
 * one wrapped in useCallback), or it reloads on every render.
 */
export function useQuery<T>(load: (signal: AbortSignal) => Promise<T>): Query<T> {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);

  useScreenFocus(
    useCallback(() => {
      const controller = new AbortController();
      setLoading(true);
      load(controller.signal)
        .then((value) => {
          if (controller.signal.aborted) return;
          setData(value);
          setError(null);
          setLoading(false);
        })
        .catch((reason: unknown) => {
          if (controller.signal.aborted || reason instanceof AbortedError) return;
          // Stay loading: the router is about to leave, so show no empty state.
          if (reason instanceof SignedOutError) return;
          setError(reason);
          setLoading(false);
        });
      return () => controller.abort();
      // `version` is listed so reload() runs the effect again.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [load, version]),
  );

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { data, error, loading, reload };
}
