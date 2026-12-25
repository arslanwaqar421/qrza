"use client";

import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ApiError, listDevices, signOutDevice, type DeviceSession } from "@/lib/client/api";
import { localDateTime } from "@/lib/client/dates";
import { deviceLabel, placeLabel } from "@/lib/client/device-label";
import { dialogs } from "@/lib/client/dialogs";
import { useRead } from "@/lib/client/use-load";

/** Where the user is signed in, with a way to sign out every other session. */
export function Devices() {
  const { load, reload } = useRead<DeviceSession[]>("devices", null, listDevices);
  return (
    <section className="stack card" aria-label="Signed-in devices">
      <h2>Signed-in devices</h2>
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
      {load.state === "ready" && (
        <>
          <ul className="list">
            {load.data.map((session) => (
              <Device key={session.id} session={session} onSignedOut={reload} />
            ))}
          </ul>
          {load.data.every((session) => session.current) && <p className="muted">No other signed-in devices.</p>}
          {load.data.some(placeLabel) && (
            // DB-IP's licence asks for this link wherever a place is shown.
            <p className="muted">
              Places are estimated and can be off, most of all on mobile data.{" "}
              <a href="https://db-ip.com" target="_blank" rel="noopener noreferrer">
                IP Geolocation by DB-IP
              </a>
            </p>
          )}
        </>
      )}
    </section>
  );
}

function Device({ session, onSignedOut }: { session: DeviceSession; onSignedOut: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const label = deviceLabel(session);
  const place = placeLabel(session);

  async function signOut() {
    const sure = await dialogs.confirm({
      title: `Sign out ${label}?`,
      text: "Someone using it will have to sign in again.",
      action: "Sign out",
    });
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await signOutDevice(session.id);
    } catch (caught) {
      // Already signed out elsewhere: the reload drops it, so there is nothing to report.
      if (!(caught instanceof ApiError && caught.code === "session_not_found")) {
        setError(caught);
        setBusy(false);
        return;
      }
    }
    // Stays disabled: the reloaded list no longer has this session.
    onSignedOut();
  }

  return (
    <li className="stack card">
      <span>
        <strong>{label}</strong>
        {session.current && <span className="muted"> · This browser</span>}
      </span>
      {place && <span>{place}</span>}
      <span className="muted">
        Signed in {localDateTime(session.created_at)} · Last used {localDateTime(session.last_used_at)}
      </span>
      {!session.current && (
        <div className="row">
          <button
            type="button"
            className="secondary"
            aria-label={`Sign out ${label}`}
            onClick={() => void signOut()}
            disabled={busy}
          >
            Sign out
          </button>
        </div>
      )}
      {error !== null && <ErrorText error={error} />}
    </li>
  );
}
