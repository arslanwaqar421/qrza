// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";

import { GoogleLink } from "../google-link";

vi.mock("@/lib/client/session", () => ({
  useAccount: () => ({ id: "me", email: "ayesha@example.pk" }),
}));

const METHODS = "GET /api/session/identities";
const FINISH = "POST /api/session/google/link/finish";
const LINK = "POST /api/session/google/link";
const UNLINK = "DELETE /api/session/identities/google";
const LOGIN = "POST /api/session/login";
const GOOGLE = { provider: "google", provider_email: "ayesha@gmail.com", linked_at: "2026-12-20T10:00:00Z" };

function methods(overrides: Partial<{ items: unknown[]; has_password: boolean; google_available: boolean }> = {}) {
  return () => Response.json({ items: [], has_password: true, google_available: true, ...overrides });
}

function visit(query: string) {
  window.history.replaceState(null, "", `/account${query}`);
}

const reauth = () => Response.json({ code: "reauthentication_required" }, { status: 403 });

beforeEach(() => visit(""));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Google sign-in section", () => {
  it("offers to link Google when it is not linked", async () => {
    stubFetch({ [METHODS]: methods() });
    render(<GoogleLink />);
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
  });

  it("starts linking and sends the browser to Google", async () => {
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
    } as unknown as Location);
    stubFetch({ [METHODS]: methods(), [LINK]: () => Response.json({ url: "https://accounts.google.com/x" }) });
    render(<GoogleLink />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Link Google" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/x"));
  });

  it("shows the linked email and date with an Unlink button", async () => {
    stubFetch({ [METHODS]: methods({ items: [GOOGLE] }) });
    render(<GoogleLink />);
    expect(await screen.findByText("ayesha@gmail.com")).toBeTruthy();
    expect(screen.getByText(new Date(GOOGLE.linked_at).toLocaleDateString())).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unlink" })).toHaveProperty("disabled", false);
    expect(screen.queryByRole("button", { name: "Link Google" })).toBeNull();
  });

  it("has no Link button when Google is unavailable, but still unlinks a linked account", async () => {
    const calls = stubFetch({ [METHODS]: methods({ google_available: false }) });
    const first = render(<GoogleLink />);
    expect(await screen.findByText(/isn't available right now/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Google" })).toBeNull();
    first.unmount();

    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    stubFetch({ [METHODS]: methods({ google_available: false, items: [GOOGLE] }), [UNLINK]: () => new Response(null, { status: 204 }) });
    render(<GoogleLink />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Unlink" }));
    await waitFor(() => expect(screen.getByText("Google unlinked.")).toBeTruthy());
    expect(calls.length).toBeGreaterThan(0);
  });

  it("finishes the link once after the return, even in strict mode, and removes the query", async () => {
    let linked = false;
    const calls = stubFetch({
      [METHODS]: () => methods({ items: linked ? [GOOGLE] : [] })(),
      [FINISH]: () => {
        linked = true;
        return Response.json(GOOGLE, { status: 201 });
      },
    });
    visit("?google=link");
    render(
      <StrictMode>
        <GoogleLink />
      </StrictMode>,
    );
    expect(await screen.findByText("Google linked.")).toBeTruthy();
    expect(await screen.findByText("ayesha@gmail.com")).toBeTruthy();
    expect(calls.filter((c) => c.key === FINISH)).toHaveLength(1);
    expect(window.location.search).toBe("");
  });

  it("says linking was cancelled", async () => {
    const calls = stubFetch({ [METHODS]: methods() });
    visit("?google=cancelled");
    render(<GoogleLink />);
    expect(await screen.findByText("Linking Google was cancelled.")).toBeTruthy();
    expect(calls.some((c) => c.key === FINISH)).toBe(false);
    expect(window.location.search).toBe("");
  });

  it("explains a refused link in plain words", async () => {
    stubFetch({ [METHODS]: methods(), [FINISH]: () => Response.json({ code: "identity_already_linked" }, { status: 409 }) });
    visit("?google=link");
    render(<GoogleLink />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/already linked to another QRZA user/);
  });

  it("unlinks only after confirmation, then reloads", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    let linked = true;
    const calls = stubFetch({
      [METHODS]: () => methods({ items: linked ? [GOOGLE] : [] })(),
      [UNLINK]: () => {
        linked = false;
        return new Response(null, { status: 204 });
      },
    });
    render(<GoogleLink />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Unlink" }));
    expect(calls.some((c) => c.key === UNLINK)).toBe(false);
    await user.click(screen.getByRole("button", { name: "Unlink" }));
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(calls.filter((c) => c.key === UNLINK)).toHaveLength(1);
  });

  it("disables Unlink without a password and says how to get one", async () => {
    stubFetch({ [METHODS]: methods({ items: [GOOGLE], has_password: false }) });
    render(<GoogleLink />);
    expect(await screen.findByRole("button", { name: "Unlink" })).toHaveProperty("disabled", true);
    expect(screen.getByText(/only way to sign in/)).toBeTruthy();
    expect(screen.getByText(/Forgot password/)).toBeTruthy();
  });

  it("explains a last_sign_in_method refusal", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    stubFetch({
      [METHODS]: methods({ items: [GOOGLE] }),
      [UNLINK]: () => Response.json({ code: "last_sign_in_method" }, { status: 409 }),
    });
    render(<GoogleLink />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Unlink" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Forgot password/);
  });

  it("asks for the password when unlinking needs a recent sign-in, then retries", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let signedIn = false;
    let linked = true;
    const calls = stubFetch({
      [METHODS]: () => methods({ items: linked ? [GOOGLE] : [] })(),
      [UNLINK]: () => {
        if (!signedIn) return reauth();
        linked = false;
        return new Response(null, { status: 204 });
      },
      [LOGIN]: () => {
        signedIn = true;
        return Response.json({ user: { id: "me" } });
      },
    });
    render(<GoogleLink />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Unlink" }));
    await user.type(await screen.findByLabelText("Password"), "correct horse");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Google unlinked.")).toBeTruthy();
    expect(calls.filter((c) => c.key === UNLINK)).toHaveLength(2);
  });

  it("asks for the password when linking needs a recent sign-in, then starts Google again", async () => {
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as unknown as Location);
    let signedIn = false;
    stubFetch({
      [METHODS]: methods(),
      [LINK]: () => (signedIn ? Response.json({ url: "https://accounts.google.com/y" }) : reauth()),
      [LOGIN]: () => {
        signedIn = true;
        return Response.json({ user: { id: "me" } });
      },
    });
    render(<GoogleLink />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Link Google" }));
    await user.type(await screen.findByLabelText("Password"), "correct horse");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/y"));
  });

  it("asks for the password when finishing needs a recent sign-in", async () => {
    stubFetch({ [METHODS]: methods(), [FINISH]: reauth });
    visit("?google=link");
    render(<GoogleLink />);
    expect(await screen.findByLabelText("Password")).toBeTruthy();
    expect(screen.getByText(/confirm your password to link Google/)).toBeTruthy();
  });

  it("shows a failed load with Try again, and recovers", async () => {
    let fail = true;
    stubFetch({
      [METHODS]: () => (fail ? Response.json({ code: "api_unreachable" }, { status: 502 }) : methods()()),
    });
    render(<GoogleLink />);
    const user = userEvent.setup();
    const retry = await screen.findByRole("button", { name: "Try again" });
    fail = false;
    await user.click(retry);
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
  });
});
