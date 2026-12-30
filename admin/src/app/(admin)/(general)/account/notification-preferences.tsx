"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { api } from "@/lib/client/api";
import { useLoad } from "@/lib/client/use-load";

/** One row of the API's category x channel matrix (GET /me/notification-preferences). */
interface Preference {
  category: string;
  mandatory: boolean;
  channels: { in_app: boolean; push: boolean; email: boolean };
}

const PATH = "/me/notification-preferences";

const CATEGORY_LABEL: Record<string, string> = {
  expense_added: "Expense added",
  expense_changed: "Expense changed",
  comment: "Comments",
  settlement_pending: "Payment waiting for confirmation",
  settlement_confirmed: "Payment confirmed",
  settlement_rejected: "Payment rejected",
  invitation: "Added to a group",
  role_changed: "Role changes",
  ownership_transfer: "Ownership transfers",
  security: "Security",
  recurring_failed: "Recurring expense failures",
};

/** The channels offered here. ``in_app`` is sent back as loaded: turning it off would hide the inbox. */
const CHANNELS = [
  ["push", "Push"],
  ["email", "Email"],
] as const;

/** A category this app doesn't know yet still gets a readable name from its code. */
function categoryName(code: string): string {
  const words = code.replace(/_/g, " ");
  return CATEGORY_LABEL[code] ?? words.charAt(0).toUpperCase() + words.slice(1);
}

/** Which notifications the signed-in user gets by push and email. */
export function NotificationPreferences() {
  const { load, reload } = useLoad<{ items: Preference[] }>(PATH);
  return (
    <section className="stack card" aria-label="Notifications">
      <h2>Notifications</h2>
      <p className="muted">
        Push goes to phones with the QRZA app. These settings apply to all your workspaces.
      </p>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && (
        <>
          <ErrorText error={load.error} />
          <div className="row">
            <button type="button" className="secondary" onClick={reload}>
              Try again
            </button>
          </div>
        </>
      )}
      {load.state === "ready" && <PreferencesForm loaded={load.data.items} />}
    </section>
  );
}

function PreferencesForm({ loaded }: { loaded: Preference[] }) {
  const [saved, setSaved] = useState(loaded);
  const [draft, setDraft] = useState(loaded);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const changed = draft.some((item, index) =>
    CHANNELS.some(([channel]) => item.channels[channel] !== saved[index]?.channels[channel]),
  );

  function set(category: string, channel: "push" | "email", on: boolean) {
    setDone(false);
    setDraft((items) =>
      items.map((item) =>
        item.category === category ? { ...item, channels: { ...item.channels, [channel]: on } } : item,
      ),
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setDone(false);
    setError(null);
    try {
      // The PUT takes the whole matrix, and refuses ``mandatory`` as an extra field.
      const answer = await api<{ items: Preference[] }>(PATH, {
        method: "PUT",
        body: { items: draft.map(({ category, channels }) => ({ category, channels })) },
      });
      setSaved(answer.items);
      setDraft(answer.items);
      setDone(true);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Notification preferences">
      <div className="scroll">
        <table className="small">
          <thead>
            <tr>
              <th scope="col">Type</th>
              {CHANNELS.map(([channel, label]) => (
                <th key={channel} scope="col">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {draft.map((item) => (
              <tr key={item.category}>
                <th scope="row">
                  {categoryName(item.category)}
                  {item.mandatory && <span className="muted"> · Always on</span>}
                </th>
                {CHANNELS.map(([channel, label]) => (
                  <td key={channel}>
                    <input
                      type="checkbox"
                      aria-label={`${categoryName(item.category)}, ${label.toLowerCase()}`}
                      checked={item.mandatory || item.channels[channel]}
                      disabled={item.mandatory || busy}
                      onChange={(event) => set(item.category, channel, event.target.checked)}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {error !== null && <ErrorText error={error} />}
      {done && (
        <p role="status" className="ok">
          Saved.
        </p>
      )}
      <div className="row">
        <button type="submit" disabled={busy || !changed}>
          {busy ? "Saving…" : "Save notifications"}
        </button>
      </div>
    </form>
  );
}
