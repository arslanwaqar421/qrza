// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";

import { DeactivateAccount } from "../deactivate-account";
import { DeleteAccount } from "../delete-account";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", email: "ayesha@example.pk" }) }));

const LOGIN = "POST /api/session/login";
const LOGOUT = "POST /api/session/logout";
const gone = () => new Response(null, { status: 204 });
const refuse = (status: number, code: string) => () => Response.json({ code }, { status });

afterEach(() => {
  cleanup();
  replace.mockReset();
});

const WAYS = [
  {
    name: "deactivating",
    Section: DeactivateAccount,
    call: "POST /api/bff/me/deactivate",
    open: "Deactivate account",
    confirm: "Deactivate my account",
    landing: "/sign-in?closed=deactivated",
    accepted: () => new Response(null, { status: 202 }),
    unsettled: "open_balances",
  },
  {
    name: "deleting",
    Section: DeleteAccount,
    call: "POST /api/bff/me/deletion-request",
    open: "Request deletion",
    confirm: "Yes, delete my account",
    landing: "/sign-in?closed=deletion",
    accepted: () => Response.json({ deletion_at: "2027-01-24T10:00:00Z" }, { status: 202 }),
    unsettled: "member_has_open_balances",
  },
];

describe.each(WAYS)("$name the account", ({ Section, call, open, confirm, landing, accepted, unsettled }) => {
  const press = (name: string) => userEvent.setup().click(screen.getByRole("button", { name }));

  it("sends nothing before confirming, and Cancel closes the question", async () => {
    const calls = stubFetch({});
    render(<Section />);
    await press(open);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
    await press("Cancel");
    expect(screen.queryByRole("button", { name: confirm })).toBeNull();
    expect(calls).toEqual([]);
  });

  it("does it once on a double click, signs out and goes to sign-in", async () => {
    const calls = stubFetch({ [call]: accepted, [LOGOUT]: gone });
    render(<Section />);
    await press(open);
    await userEvent.setup().dblClick(screen.getByRole("button", { name: confirm }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith(landing));
    expect(calls.map((c) => c.key)).toEqual([call, LOGOUT]);
  });

  it("still goes to sign-in when signing out fails", async () => {
    stubFetch({ [call]: accepted, [LOGOUT]: refuse(502, "api_unreachable") });
    render(<Section />);
    await press(open);
    await press(confirm);
    await waitFor(() => expect(replace).toHaveBeenCalledWith(landing));
  });

  it.each([
    [unsettled, 409, /Settle everything/],
    ["last_owner", 409, /Hand it over to someone else or archive it/],
    ["rate_limited", 429, /Too many attempts/],
  ])("explains %s and stays signed in", async (code, status, words) => {
    const calls = stubFetch({ [call]: refuse(status, code) });
    render(<Section />);
    await press(open);
    await press(confirm);
    expect((await screen.findByRole("alert")).textContent).toMatch(words);
    expect(calls.map((c) => c.key)).toEqual([call]);
    expect(replace).not.toHaveBeenCalled();
  });

  it("asks for the password when the sign-in is old, then goes on", async () => {
    let fresh = false;
    const calls = stubFetch({
      [call]: () => (fresh ? accepted() : refuse(403, "reauthentication_required")()),
      [LOGIN]: () => {
        fresh = true;
        return Response.json({ user: { id: "me" } });
      },
      [LOGOUT]: gone,
    });
    render(<Section />);
    await press(open);
    await press(confirm);
    await userEvent.setup().type(await screen.findByLabelText("Password"), "correct horse");
    expect(screen.getByText(/sign in with Google/)).toBeTruthy();
    await press("Confirm");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(landing));
    expect(calls.map((c) => c.key)).toEqual([call, LOGIN, call, LOGOUT]);
  });
});
