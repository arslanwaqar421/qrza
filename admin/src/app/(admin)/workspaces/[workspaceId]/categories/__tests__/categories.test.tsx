// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import CategoriesPage from "../page";

afterEach(cleanup);

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/categories`;
const ITEMS = [
  { id: "c1", name: "Food & Dining", icon: "tag", color: "#22C55E", system: true, version: 1, status: "active" },
  { id: "c2", name: "Fuel", icon: "tag", color: "red;background:url(x)", system: false, version: 3, status: "active" },
];
const FUEL = { ...ITEMS[1], color: "#EF4444" };
const LIST = `GET ${BASE}?limit=100`;

function problem(status: number, code: string) {
  return Response.json({ code }, { status });
}

async function openEdit() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Edit Fuel" }));
  return user;
}

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <CategoriesPage />
    </WorkspaceContext.Provider>,
  );
}

describe("categories page", () => {
  it("shows more categories a page at a time", async () => {
    stubFetch({
      [`GET ${BASE}?limit=100`]: () => Response.json({ data: ITEMS.slice(0, 1), next_cursor: "c1" }),
      [`GET ${BASE}?limit=100&cursor=c1`]: () => Response.json({ data: ITEMS.slice(1), next_cursor: null }),
    });
    renderAs(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Fuel")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("lists built-in and own categories and only uses safe colours", async () => {
    stubFetch({ [`GET ${BASE}?limit=100`]: () => Response.json({ data: ITEMS, next_cursor: null }) });
    renderAs(workspace({ role: "viewer" }));
    await screen.findByText("Fuel");
    expect(screen.getByText("Built in")).toBeTruthy();
    const swatches = document.querySelectorAll<HTMLElement>(".swatch");
    expect(swatches[1].style.backgroundColor).toBe("transparent");
    expect(screen.queryByRole("button", { name: "New category" })).toBeNull();
  });

  it("adds a category", async () => {
    const calls = stubFetch({
      [`GET ${BASE}?limit=100`]: () => Response.json({ data: [], next_cursor: null }),
      [`POST ${BASE}`]: () => Response.json(ITEMS[1], { status: 201 }),
    });
    renderAs(workspace({ role: "member" }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New category" }));
    await user.type(screen.getByLabelText("Name"), "Fuel");
    await user.click(screen.getByRole("button", { name: "Add category" }));
    await waitFor(() => expect(calls.some((c) => c.key === `POST ${BASE}`)).toBe(true));
    expect(calls.find((c) => c.key === `POST ${BASE}`)?.body).toEqual({ name: "Fuel", color: "#64748B" });
  });
});

describe("editing and archiving", () => {
  const listRoute = { [LIST]: () => Response.json({ data: ITEMS, next_cursor: null }) };

  it.each(["owner", "admin"] as const)("offers %s Edit and Archive on custom rows only", async (role) => {
    stubFetch(listRoute);
    renderAs(workspace({ role }));
    await screen.findByText("Fuel");
    expect(screen.getByRole("button", { name: "Edit Fuel" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Archive Fuel" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Food & Dining/ })).toBeNull();
  });

  it.each(["member", "viewer"] as const)("hides Edit and Archive from a %s", async (role) => {
    stubFetch(listRoute);
    renderAs(workspace({ role }));
    await screen.findByText("Fuel");
    expect(screen.queryByRole("button", { name: /^(Edit|Archive) / })).toBeNull();
  });

  it("sends If-Match and only the changed fields, colour upper-cased", async () => {
    let ifMatch: string | null = null;
    const calls = stubFetch({
      ...listRoute,
      [`PATCH ${BASE}/c2`]: (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json({ ...FUEL, name: "Petrol", version: 4 });
      },
    });
    renderAs(workspace());
    const user = await openEdit();
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    const name = screen.getByLabelText("Name of Fuel");
    await user.clear(name);
    await user.type(name, "Petrol");
    expect(save.disabled).toBe(false);
    await user.click(save);
    expect(await screen.findByText("Petrol")).toBeTruthy();
    expect(ifMatch).toBe('"3"');
    expect(calls.find((c) => c.key === `PATCH ${BASE}/c2`)?.body).toEqual({ name: "Petrol" });
    expect(screen.queryByRole("form", { name: "Edit Fuel" })).toBeNull();
  });

  it("cancels an edit without a request", async () => {
    const calls = stubFetch(listRoute);
    renderAs(workspace());
    const user = await openEdit();
    await user.type(screen.getByLabelText("Name of Fuel"), "x");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form", { name: "Edit Fuel" })).toBeNull();
    expect(calls.every((c) => c.key.startsWith("GET"))).toBe(true);
  });

  it("keeps the form open when the name is taken", async () => {
    stubFetch({ ...listRoute, [`PATCH ${BASE}/c2`]: () => problem(409, "category_exists") });
    renderAs(workspace());
    const user = await openEdit();
    await user.type(screen.getByLabelText("Name of Fuel"), "s");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("A category with this name already exists.");
    expect(screen.getByRole("form", { name: "Edit Fuel" })).toBeTruthy();
  });

  it("says the category changed and reloads on a stale version", async () => {
    const calls = stubFetch({ ...listRoute, [`PATCH ${BASE}/c2`]: () => problem(412, "version_conflict") });
    renderAs(workspace());
    const user = await openEdit();
    await user.type(screen.getByLabelText("Name of Fuel"), "s");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This category changed since you opened it");
    await waitFor(() => expect(calls.filter((c) => c.key === LIST).length).toBe(2));
  });

  it("archives after confirmation and reloads the list", async () => {
    let archived = false;
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: archived ? ITEMS.slice(0, 1) : ITEMS, next_cursor: null }),
      [`POST ${BASE}/c2/archive`]: () => {
        archived = true;
        return Response.json({ ...ITEMS[1], status: "archived" });
      },
    });
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    renderAs(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Archive Fuel" }));
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: "Archive Fuel?" }));
    await waitFor(() => expect(screen.queryByText("Fuel")).toBeNull());
    expect(calls.some((c) => c.key === `POST ${BASE}/c2/archive`)).toBe(true);
    confirm.mockRestore();
  });

  it("sends nothing when the archive confirmation is declined", async () => {
    const calls = stubFetch(listRoute);
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    renderAs(workspace());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Archive Fuel" }));
    expect(calls.every((c) => c.key.startsWith("GET"))).toBe(true);
    confirm.mockRestore();
  });
});
