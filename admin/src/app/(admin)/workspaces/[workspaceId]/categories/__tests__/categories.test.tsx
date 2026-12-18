// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import CategoriesPage from "../page";

afterEach(cleanup);

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/categories`;
const ITEMS = [
  { id: "c1", name: "Food & Dining", icon: "tag", color: "#22C55E", system: true },
  { id: "c2", name: "Fuel", icon: "tag", color: "red;background:url(x)", system: false },
];

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <CategoriesPage />
    </WorkspaceContext.Provider>,
  );
}

describe("categories page", () => {
  it("says when only the first 200 are shown", async () => {
    stubFetch({ [`GET ${BASE}?limit=200`]: () => Response.json({ items: ITEMS, next_offset: 200 }) });
    renderAs(workspace());
    expect(await screen.findByText("Showing the first 200.")).toBeTruthy();
  });

  it("lists built-in and own categories and only uses safe colours", async () => {
    stubFetch({ [`GET ${BASE}?limit=200`]: () => Response.json({ items: ITEMS, next_offset: null }) });
    renderAs(workspace({ role: "viewer" }));
    await screen.findByText("Fuel");
    expect(screen.getByText("· built in")).toBeTruthy();
    const swatches = document.querySelectorAll<HTMLElement>(".swatch");
    expect(swatches[1].style.backgroundColor).toBe("transparent");
    expect(screen.queryByRole("form", { name: "Add category" })).toBeNull();
  });

  it("adds a category", async () => {
    const calls = stubFetch({
      [`GET ${BASE}?limit=200`]: () => Response.json({ items: [], next_offset: null }),
      [`POST ${BASE}`]: () => Response.json(ITEMS[1], { status: 201 }),
    });
    renderAs(workspace({ role: "member" }));
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Name"), "Fuel");
    await user.click(screen.getByRole("button", { name: "Add category" }));
    await waitFor(() => expect(calls.some((c) => c.key === `POST ${BASE}`)).toBe(true));
    expect(calls.find((c) => c.key === `POST ${BASE}`)?.body).toEqual({ name: "Fuel", color: "#64748B" });
  });
});
