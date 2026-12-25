"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Modal } from "@/components/modal";
import { PageHead } from "@/components/page-head";
import { ShowMore } from "@/components/show-more";
import { api, ApiError } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { canCreateCategory, canManageCategory } from "@/lib/client/permissions";
import type { Category } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

const HEX = /^#[0-9A-F]{6}$/i;

export default function CategoriesPage() {
  const { workspace } = useWorkspace();
  const list = useCursorList<Category>(`/workspaces/${workspace.id}/categories?limit=100`);
  const { load, reload, items } = list;
  const [creating, setCreating] = useState(false);

  return (
    <section className="stack">
      <PageHead title="Categories">
        {canCreateCategory(workspace) && (
          <button type="button" onClick={() => setCreating(true)}>
            New category
          </button>
        )}
      </PageHead>
      {creating && (
        <Modal title="New category" onClose={() => setCreating(false)}>
          <CreateCategory
            onCreated={() => {
              setCreating(false);
              dialogs.toast("Category added");
              reload();
            }}
          />
        </Modal>
      )}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <ul className="list">
          {items.map((category) => (
            <CategoryRow key={category.id} category={category} onChanged={reload} />
          ))}
        </ul>
      )}
      <ShowMore list={list} />
    </section>
  );
}

function Swatch({ color }: { color: string }) {
  // Only a validated #RRGGBB value ever reaches the style attribute.
  return (
    <span className="tile-icon" aria-hidden="true">
      <span className="swatch" style={{ backgroundColor: HEX.test(color) ? color : "transparent" }} />
    </span>
  );
}

function CategoryRow({ category: listed, onChanged }: { category: Category; onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const [saved, setSaved] = useState<Category | null>(null);
  // The category as this row last saved it, until the list reads a newer one.
  const category = saved !== null && saved.version >= listed.version ? saved : listed;
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(category.name);
  const [color, setColor] = useState(category.color);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [conflict, setConflict] = useState(false);
  const manageable = !category.system && canManageCategory(workspace);
  const path = `/workspaces/${workspace.id}/categories/${category.id}`;

  const changes: { name?: string; color?: string } = {};
  if (name !== category.name) changes.name = name;
  if (color.toUpperCase() !== category.color.toUpperCase()) changes.color = color.toUpperCase();
  const changed = Object.keys(changes).length > 0;

  function open() {
    setName(category.name);
    setColor(category.color);
    setError(null);
    setConflict(false);
    setEditing(true);
  }

  /** Run one call; a stale version closes the form and reads the list again. */
  async function run(call: () => Promise<void>, keepFormOnError: boolean) {
    setBusy(true);
    setError(null);
    setConflict(false);
    try {
      await call();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 412 && caught.code === "version_conflict") {
        setConflict(true);
        setEditing(false);
        onChanged();
      } else {
        setError(caught);
        if (!keepFormOnError) setEditing(false);
      }
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!changed) return;
    void run(async () => {
      const updated = await api<Category>(path, {
        method: "PATCH",
        ifMatch: `"${category.version}"`,
        body: changes,
      });
      setSaved(updated);
      setEditing(false);
    }, true);
  }

  async function archive() {
    const sure = await dialogs.confirm({
      title: `Archive ${category.name}?`,
      text: "It stays on existing expenses but can't be picked for new ones.",
      action: "Archive",
      stop: true,
    });
    if (!sure) return;
    void run(async () => {
      await api<Category>(`${path}/archive`, { method: "POST" });
      onChanged();
    }, false);
  }

  return (
    <li className="line">
      {editing ? (
        <form onSubmit={save} className="stack form grow" aria-label={`Edit ${category.name}`}>
          <label>
            Name
            <input
              aria-label={`Name of ${category.name}`}
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
              maxLength={50}
            />
          </label>
          <label>
            Colour
            <input
              aria-label={`Colour of ${category.name}`}
              type="color"
              value={HEX.test(color) ? color.toLowerCase() : "#64748b"}
              onChange={(event) => setColor(event.target.value)}
            />
          </label>
          {error !== null && <ErrorText error={error} />}
          <div className="row">
            <button type="submit" disabled={busy || !changed}>
              {busy ? "Saving…" : "Save"}
            </button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <>
          <Swatch color={category.color} />
          <span className="grow">
            <span className="title">{category.name}</span>
            {category.system && <span className="sub">Built in</span>}
            {conflict && (
              <span role="alert" className="fail">
                This category changed since you opened it
              </span>
            )}
            {error !== null && <ErrorText error={error} />}
          </span>
          {manageable && (
            <>
              <button type="button" className="link" disabled={busy} onClick={open} aria-label={`Edit ${category.name}`}>
                Edit
              </button>
              <button
                type="button"
                className="link"
                disabled={busy}
                onClick={archive}
                aria-label={`Archive ${category.name}`}
              >
                Archive
              </button>
            </>
          )}
        </>
      )}
    </li>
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
    <form onSubmit={submit} className="stack" aria-label="Add category">
      <label>
        Name
        <input name="name" required maxLength={50} />
      </label>
      <label>
        Colour
        <input name="color" type="color" defaultValue="#64748b" />
      </label>
      {error !== null && <ErrorText error={error} />}
      <div className="end-row">
        <button type="submit" disabled={busy}>
          {busy ? "Adding…" : "Add category"}
        </button>
      </div>
    </form>
  );
}
