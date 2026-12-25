"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Icon } from "@/components/icon";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { Picture } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { api, ApiError, describeError, resendVerification } from "@/lib/client/api";
import { CURRENCIES } from "@/lib/client/currencies";
import { dialogs } from "@/lib/client/dialogs";
import { ROLE_LABEL } from "@/lib/client/labels";
import type { Workspace } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";

export function WorkspaceList() {
  const list = useCursorList<Workspace>("/workspaces?limit=100");
  const { load, reload, items } = list;
  const [creating, setCreating] = useState(false);

  return (
    <section className="stack">
      <div className="head">
        <h2 className="grow">Your workspaces</h2>
        <button type="button" onClick={() => setCreating(true)}>
          New workspace
        </button>
      </div>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (items.length === 0 ? (
          <p className="muted">You aren&apos;t in any workspace yet. Create one to start sharing expenses.</p>
        ) : (
          <ul className="list">
            {items.map((workspace) => (
              <li key={workspace.id} className="line">
                <Picture name={workspace.name} id={workspace.logo_id} kind="workspace" size={2.6} />
                <span className="grow">
                  <Link className="title cover" href={`/workspaces/${workspace.id}`}>
                    {workspace.name}
                  </Link>
                  <span className="sub">
                    {ROLE_LABEL[workspace.role]} · {workspace.base_currency}
                    {workspace.status === "archived" && " · archived"}
                  </span>
                </span>
                <Icon name="next" size={20} />
              </li>
            ))}
          </ul>
        ))}
      <ShowMore list={list} />
      {creating && (
        <Modal title="Create a workspace" onClose={() => setCreating(false)}>
          <CreateWorkspace
            onCreated={() => {
              setCreating(false);
              reload();
            }}
          />
        </Modal>
      )}
    </section>
  );
}

function CreateWorkspace({ onCreated }: { onCreated: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api<Workspace>("/workspaces", {
        method: "POST",
        body: {
          name: String(form.get("name") ?? ""),
          description: String(form.get("description") ?? "") || null,
          base_currency: String(form.get("base_currency") ?? "PKR"),
        },
      });
      dialogs.toast("Workspace created");
      onCreated();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Create workspace">
      <label>
        Name
        <input name="name" required maxLength={80} />
      </label>
      <label>
        Description
        <input name="description" maxLength={500} />
      </label>
      <label>
        Base currency
        <select name="base_currency" defaultValue="PKR">
          {CURRENCIES.map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
      {error !== null &&
        (error instanceof ApiError && error.code === "email_not_verified" ? (
          <VerifyToCreate />
        ) : (
          <ErrorText error={error} />
        ))}
      <div className="end-row">
        <button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create workspace"}
        </button>
      </div>
    </form>
  );
}

/** The API creates organization workspaces only for a verified email address. */
function VerifyToCreate() {
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  async function resend() {
    setState("sending");
    setError(null);
    try {
      await resendVerification();
      setState("sent");
    } catch (caught) {
      setError(describeError(caught));
      setState("idle");
    }
  }

  return (
    <div role="alert" className="stack">
      <p className="fail">
        Verify your email address before creating a workspace. Open the link we emailed you, then try again.
      </p>
      {state === "sent" ? (
        <p role="status" className="ok">
          A new link is on its way.
        </p>
      ) : (
        <button type="button" className="secondary" onClick={resend} disabled={state === "sending"}>
          {state === "sending" ? "Sending…" : "Resend verification email"}
        </button>
      )}
      {error && <p className="fail">{error}</p>}
    </div>
  );
}
