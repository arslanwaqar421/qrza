// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { stubFetch, workspace } from "@/lib/client/__tests__/fixtures";

import { WorkspaceList } from "../workspace-list";

afterEach(cleanup);

describe("WorkspaceList", () => {
  it("asks an unverified user to verify before creating a workspace, with a resend", async () => {
    const calls = stubFetch({
      "GET /api/bff/workspaces?limit=100": () => Response.json({ data: [], next_cursor: null }),
      "POST /api/bff/workspaces": () =>
        Response.json({ code: "email_not_verified", detail: "Verify your email to create a workspace." }, { status: 403 }),
      "POST /api/session/resend-verification": () => new Response(null, { status: 202 }),
    });
    render(<WorkspaceList />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "New workspace" }));
    await user.type(screen.getByLabelText("Name"), "Office");
    await user.click(screen.getByRole("button", { name: "Create workspace" }));
    expect(await screen.findByText(/Verify your email address before creating a workspace/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Resend verification email" }));
    expect(await screen.findByText("A new link is on its way.")).toBeTruthy();
    expect(calls.some((c) => c.key === "POST /api/session/resend-verification")).toBe(true);
  });

  it("lists workspaces with role and currency", async () => {
    stubFetch({
      "GET /api/bff/workspaces?limit=100": () =>
        Response.json({ data: [workspace(), workspace({ id: "w2", name: "Office", role: "viewer", status: "archived" })], next_cursor: null }),
    });
    render(<WorkspaceList />);
    expect(await screen.findByRole("link", { name: "Flat 4" })).toBeTruthy();
    expect(screen.getByText(/Viewer · PKR · archived/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("shows more workspaces a page at a time", async () => {
    stubFetch({
      "GET /api/bff/workspaces?limit=100": () => Response.json({ data: [workspace()], next_cursor: "c1" }),
      "GET /api/bff/workspaces?limit=100&cursor=c1": () =>
        Response.json({ data: [workspace({ id: "w2", name: "Office" })], next_cursor: null }),
    });
    render(<WorkspaceList />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("link", { name: "Office" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("creates a workspace and reloads the list", async () => {
    let created = false;
    const calls = stubFetch({
      "GET /api/bff/workspaces?limit=100": () =>
        Response.json({ data: created ? [workspace({ name: "Trip" })] : [], next_cursor: null }),
      "POST /api/bff/workspaces": () => {
        created = true;
        return Response.json(workspace({ name: "Trip" }), { status: 201 });
      },
    });
    render(<WorkspaceList />);
    await screen.findByText(/aren't in any workspace/);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "New workspace" }));
    await user.type(screen.getByLabelText("Name"), "Trip");
    await user.selectOptions(screen.getByLabelText("Base currency"), "USD");
    await user.click(screen.getByRole("button", { name: "Create workspace" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Trip" })).toBeTruthy());
    expect(calls.find((c) => c.key === "POST /api/bff/workspaces")?.body).toEqual({
      name: "Trip",
      description: null,
      base_currency: "USD",
    });
  });

  it("takes the description on one line, as the API refuses line breaks there", async () => {
    stubFetch({
      "GET /api/bff/workspaces?limit=100": () => Response.json({ data: [], next_cursor: null }),
    });
    render(<WorkspaceList />);
    await screen.findByText(/aren't in any workspace/);
    await userEvent.setup().click(screen.getByRole("button", { name: "New workspace" }));
    expect(screen.getByLabelText("Description").tagName).toBe("INPUT");
  });

  it("shows the API's field errors with a refused create", async () => {
    stubFetch({
      "GET /api/bff/workspaces?limit=100": () => Response.json({ data: [], next_cursor: null }),
      "POST /api/bff/workspaces": () =>
        Response.json(
          {
            code: "validation_failed",
            errors: [{ pointer: "name", message: "Value error, must not contain control characters" }],
          },
          { status: 422 },
        ),
    });
    render(<WorkspaceList />);
    await screen.findByText(/aren't in any workspace/);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "New workspace" }));
    await user.type(screen.getByLabelText("Name"), "Trip");
    await user.click(screen.getByRole("button", { name: "Create workspace" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Some of the details aren't valid.");
    expect(alert.textContent).toContain("must not contain control characters");
  });

  it("shows a load error in plain words", async () => {
    stubFetch({
      "GET /api/bff/workspaces?limit=100": () => Response.json({ code: "api_unreachable" }, { status: 502 }),
    });
    render(<WorkspaceList />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/can't be reached/);
  });
});
