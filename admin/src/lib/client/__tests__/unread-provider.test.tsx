// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { UnreadProvider, unreadText, useUnread } from "../notifications";
import { stubFetch } from "./fixtures";

const navigation = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({ usePathname: () => navigation.pathname }));

afterEach(() => {
  cleanup();
  navigation.pathname = "/";
});

const COUNT = "GET /api/bff/me/notifications/unread-count";

function Badge() {
  const { load } = useUnread();
  return <p>{unreadText(load.state === "ready" ? load.data : undefined) ?? "none"}</p>;
}

describe("UnreadProvider", () => {
  it("reads the count once on mount and again on every page change", async () => {
    let count = 2;
    const calls = stubFetch({ [COUNT]: () => Response.json({ count, more: false }) });
    const view = render(
      <UnreadProvider>
        <Badge />
      </UnreadProvider>,
    );
    expect(await screen.findByText("2")).toBeTruthy();
    expect(calls.filter((c) => c.key === COUNT)).toHaveLength(1);

    // The same page again does not read it again.
    view.rerender(
      <UnreadProvider>
        <Badge />
      </UnreadProvider>,
    );
    count = 5;
    navigation.pathname = "/workspaces";
    view.rerender(
      <UnreadProvider>
        <Badge />
      </UnreadProvider>,
    );
    expect(await screen.findByText("5")).toBeTruthy();
    await waitFor(() => expect(calls.filter((c) => c.key === COUNT)).toHaveLength(2));
  });
});
