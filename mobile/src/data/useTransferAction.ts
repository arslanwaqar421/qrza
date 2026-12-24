import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo } from "react-native";

import { ApiError, messageFor } from "../api/errors";
import type { Query } from "./useQuery";

/**
 * One ownership-transfer action at a time. After a success, and after a 404 or
 * 409 (the offer changed meanwhile), the offer is read again and buttons stay
 * disabled until it has been, so none is left that can only fail. `query.data`
 * must be a new object on every load.
 */
export function useTransferAction<T>(query: Query<T>) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const inFlight = useRef(false);
  const rereading = useRef(false);
  const { data, error, reload } = query;

  function release() {
    inFlight.current = false;
    setBusy(false);
  }

  useEffect(() => {
    if (!rereading.current) return;
    rereading.current = false;
    release();
  }, [data, error]);

  function reread() {
    rereading.current = true;
    reload();
  }

  async function run(action: () => Promise<unknown>, onDone?: () => void) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await action();
      onDone?.();
      reread();
    } catch (caught) {
      const message = messageFor(caught);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      if (caught instanceof ApiError && (caught.status === 404 || caught.status === 409)) reread();
      else release();
    }
  }

  return { busy, notice, run };
}
