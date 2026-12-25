"use client";

import { useState } from "react";

import { ApiError, describeError, restoreAccount, type RestoreOffer } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";

/**
 * Shown instead of the sign-in form when the right credentials belong to a
 * deactivated account, or to one waiting to be deleted: bring it back, or not.
 */
export function RestoreAccount({
  offer,
  onRestored,
  onDecline,
  onExpired,
}: {
  offer: RestoreOffer;
  onRestored: () => void;
  onDecline: () => void;
  onExpired: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const deleting = offer.kind === "deletion_requested";
  const title = deleting ? "Your account is going to be deleted" : "Your account is deactivated";

  async function restore() {
    setBusy(true);
    setError(null);
    try {
      await restoreAccount(offer);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "token_invalid") {
        onExpired();
        return;
      }
      setError(describeError(caught));
      setBusy(false);
      return;
    }
    onRestored();
  }

  return (
    <section className="stack card" aria-label={title}>
      <h2>{title}</h2>
      <p>
        {deleting
          ? `It will be deleted${offer.deletionAt ? ` on ${localDate(offer.deletionAt)}` : " soon"}. Do you want to keep it?`
          : "Nothing was erased. Reactivate it to pick up where you left off."}
      </p>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <div className="row">
        <button type="button" autoFocus onClick={() => void restore()} disabled={busy}>
          {busy ? "Signing in…" : deleting ? "Cancel deletion and sign in" : "Reactivate my account"}
        </button>
        <button type="button" className="secondary" onClick={onDecline} disabled={busy}>
          Not now
        </button>
      </div>
    </section>
  );
}
