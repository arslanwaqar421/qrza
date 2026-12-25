"use client";

import { useEffect, useRef, useState } from "react";

import { ConfirmPassword } from "@/components/confirm-password";
import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import {
  ApiError,
  LAST_SIGN_IN_METHOD,
  sessionCall,
  type Identity,
  type SignInMethods,
} from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { useRead } from "@/lib/client/use-load";

const PATH = "/identities";

const readMethods = (path: string) => sessionCall<SignInMethods>(path);

type Action = "link" | "unlink";

/**
 * The "Google sign-in" section of the Account page: whether Google is linked,
 * link it, unlink it. Linking leaves for Google and comes back to
 * /account?google=link; Google's return is cross-site, so the page finishes the
 * link with a same-origin POST (see lib/server/google). Linking and unlinking
 * need a recent sign-in: on reauthentication_required the user confirms their
 * password and the step is tried again.
 */
export function GoogleLink() {
  const { load, reload } = useRead<SignInMethods>(PATH, null, readMethods);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [needsPassword, setNeedsPassword] = useState<Action | null>(null);
  // Set at once and kept across React strict mode's second effect run, so the
  // one-time code is spent once.
  const handledReturn = useRef(false);

  async function run(action: Action) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (action === "link") {
        const { url } = await sessionCall<{ url: string }>("/google/link", "POST");
        window.location.assign(url);
        return;
      }
      await sessionCall("/identities/google", "DELETE");
      setNeedsPassword(null);
      setNotice("Google unlinked.");
      reload();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "reauthentication_required") {
        setNeedsPassword(action);
      } else {
        setError(caught);
      }
    } finally {
      setBusy(false);
    }
  }

  async function finish() {
    setBusy(true);
    try {
      await sessionCall("/google/link/finish", "POST");
      setNeedsPassword(null);
      setNotice("Google linked.");
      reload();
    } catch (caught) {
      // The code is spent, so the Google step starts again after the password.
      if (caught instanceof ApiError && caught.code === "reauthentication_required") {
        setNeedsPassword("link");
      } else {
        setError(caught);
      }
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (handledReturn.current) return;
    const url = new URL(window.location.href);
    const outcome = url.searchParams.get("google");
    if (outcome === null) return;
    handledReturn.current = true;
    url.searchParams.delete("google");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
    // After the effect, not in it: the outcome is read from the address bar,
    // which only the browser has.
    queueMicrotask(() => {
      if (outcome === "link") void finish();
      else if (outcome === "cancelled") setNotice("Linking Google was cancelled.");
      else if (outcome === "failed") setError(new ApiError(400, "oauth_failed"));
    });
    // finish() only uses state setters and reload, which are stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function unlink() {
    const sure = await dialogs.confirm({
      title: "Unlink Google?",
      text: "You will no longer be able to sign in with it.",
      action: "Unlink",
      stop: true,
    });
    if (!sure) return;
    void run("unlink");
  }

  return (
    <section className="stack card" aria-label="Google sign-in">
      <h2>Google sign-in</h2>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && (
        <div className="stack">
          <ErrorText error={load.error} />
          <div className="row">
            <button type="button" className="secondary" onClick={reload}>
              Try again
            </button>
          </div>
        </div>
      )}
      {load.state === "ready" && (
        <State
          methods={load.data}
          busy={busy}
          needsPassword={needsPassword}
          onLink={() => void run("link")}
          onUnlink={() => void unlink()}
          onConfirmed={() => (needsPassword === "unlink" ? run("unlink") : run("link"))}
          onCancel={() => setNeedsPassword(null)}
        />
      )}
      {error !== null && <ErrorText error={error} />}
      {notice !== null && (
        <p role="status" className="ok">
          {notice}
        </p>
      )}
    </section>
  );
}

function State({
  methods,
  busy,
  needsPassword,
  onLink,
  onUnlink,
  onConfirmed,
  onCancel,
}: {
  methods: SignInMethods;
  busy: boolean;
  needsPassword: Action | null;
  onLink: () => void;
  onUnlink: () => void;
  onConfirmed: () => Promise<void>;
  onCancel: () => void;
}) {
  const google: Identity | undefined = methods.items.find((item) => item.provider === "google");
  if (needsPassword !== null) {
    return (
      <ConfirmPassword
        text={
          needsPassword === "unlink"
            ? "For your security, confirm your password to unlink Google."
            : "For your security, confirm your password to link Google."
        }
        signOutText="Sign out and sign in again to change your sign-in methods."
        onConfirmed={onConfirmed}
        onCancel={onCancel}
      />
    );
  }
  if (google === undefined) {
    if (!methods.google_available) {
      return <p className="muted">Signing in with Google isn&apos;t available right now.</p>;
    }
    return (
      <>
        <p className="muted">Google isn&apos;t linked. Link it to sign in with your Google account.</p>
        <div className="row">
          <button type="button" onClick={onLink} disabled={busy}>
            Link Google
          </button>
        </div>
      </>
    );
  }
  return (
    <>
      <dl className="facts">
        <dt>Google account</dt>
        <dd>{google.provider_email ?? "Linked"}</dd>
        <dt>Linked on</dt>
        <dd>{new Date(google.linked_at).toLocaleDateString()}</dd>
      </dl>
      {!methods.has_password && <p className="muted">{LAST_SIGN_IN_METHOD}</p>}
      <div className="row">
        <button type="button" className="secondary" onClick={onUnlink} disabled={busy || !methods.has_password}>
          Unlink
        </button>
      </div>
    </>
  );
}
