"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { canCreateCategory } from "@/lib/client/permissions";
import type { Category, Page } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const HEX = /^#[0-9A-F]{6}$/i;

export default function CategoriesPage() {
  const { workspace } = useWorkspace();
  const { load, reload } = useLoad<Page<Category>>(`/workspaces/${workspace.id}/categories?limit=200`);

  return (
    <section className="stack">
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <ul className="list">
          {load.data.items.map((category) => (
            <li key={category.id} className="row">
              {/* Only a validated #RRGGBB value ever reaches the style attribute. */}
              <span
                className="swatch"
                aria-hidden="true"
                style={{ backgroundColor: HEX.test(category.color) ? category.color : "transparent" }}
              />
              {category.name}
              {category.system && <span className="muted"> · built in</span>}
            </li>
          ))}
        </ul>
      )}
      {load.state === "ready" && load.data.next_offset !== null && <p className="muted">Showing the first 200.</p>}
      {canCreateCategory(workspace) && <CreateCategory onCreated={reload} />}
    </section>
  );
}

function CreateCategory({ onCreated }: { onCreated: () => void }) {
  const { workspace } = useWorkspace();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setBusy(true);
    setError(null);
    try {
      await api<Category>(`/workspaces/${workspace.id}/categories`, {
        method: "POST",
        body: { name: String(form.get("name") ?? ""), color: String(form.get("color") ?? "#64748B").toUpperCase() },
      });
      formElement.reset();
      onCreated();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label="Add category">
      <h2>Add a category</h2>
      <label>
        Name
        <input name="name" required maxLength={50} />
      </label>
      <label>
        Colour
        <input name="color" type="color" defaultValue="#64748b" />
      </label>
      {error !== null && <ErrorText error={error} />}
      <button type="submit" disabled={busy}>
        {busy ? "Adding…" : "Add category"}
      </button>
    </form>
  );
}
