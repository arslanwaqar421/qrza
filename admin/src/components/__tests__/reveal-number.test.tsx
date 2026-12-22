// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";

import { REVEAL_SHOWN_MS, RevealNumber } from "../reveal-number";

const account = vi.hoisted(() => ({ value: { id: "me", email: "ayesha@example.pk" as string | null } }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => account.value }));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  account.value = { id: "me", email: "ayesha@example.pk" };
});

const PATH = "/me/payment-accounts/a1/reveal";
const REVEAL = `POST /api/bff${PATH}`;
const FULL = { id: "a1", account_number: "0000001123456702", iban: "PK36SCBL0000001123456702" };

describe("RevealNumber", () => {
  it("shows the full number and IBAN, then hides them", async () => {
    stubFetch({ [REVEAL]: () => Response.json(FULL) });
    render(<RevealNumber path={PATH} label="Meezan •••• 6702" />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Show full number of Meezan •••• 6702" }));
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(screen.getByText("PK36SCBL0000001123456702")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Hide" }));
    expect(screen.queryByText("0000001123456702")).toBeNull();
  });

  it("hides the number again after a minute", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    stubFetch({ [REVEAL]: () => Response.json({ ...FULL, iban: null }) });
    render(<RevealNumber path={PATH} label="JazzCash •••• 4567" />);
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button"));
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(screen.queryByText("IBAN")).toBeNull();
    act(() => vi.advanceTimersByTime(REVEAL_SHOWN_MS));
    expect(screen.queryByText("0000001123456702")).toBeNull();
    expect(screen.getByRole("button", { name: /Show full number/ })).toBeTruthy();
  });

  it("shows the API's rate limit", async () => {
    stubFetch({ [REVEAL]: () => Response.json({ code: "reveal_rate_limited" }, { status: 429 }) });
    render(<RevealNumber path={PATH} label="x" />);
    await userEvent.setup().click(screen.getByRole("button"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/too many full account numbers/);
  });

  it("asks for the password when its own reveal needs a recent sign-in, then reveals", async () => {
    let signedIn = false;
    const calls = stubFetch({
      [REVEAL]: () =>
        signedIn ? Response.json(FULL) : Response.json({ code: "reauthentication_required" }, { status: 403 }),
      "POST /api/session/login": () => {
        signedIn = true;
        return Response.json({ user: { id: "me" } });
      },
    });
    render(<RevealNumber path={PATH} label="x" ownAccount />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Show full number/ }));
    await user.type(await screen.findByLabelText("Password"), "correct horse");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(calls.find((c) => c.key === "POST /api/session/login")?.body).toEqual({
      email: "ayesha@example.pk",
      password: "correct horse",
    });
    expect(calls.filter((c) => c.key === REVEAL)).toHaveLength(2);
  });

  it("signs in and reveals once however often Confirm is pressed", async () => {
    let signedIn = false;
    let answerReveal: () => void = () => {};
    const calls = stubFetch({
      [REVEAL]: () => {
        if (!signedIn) return Response.json({ code: "reauthentication_required" }, { status: 403 });
        return new Promise<Response>((resolve) => {
          answerReveal = () => resolve(Response.json(FULL));
        }) as unknown as Response;
      },
      "POST /api/session/login": () => {
        signedIn = true;
        return Response.json({ user: { id: "me" } });
      },
    });
    render(<RevealNumber path={PATH} label="x" ownAccount />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Show full number/ }));
    await user.type(await screen.findByLabelText("Password"), "correct horse");
    const form = screen.getByRole("form", { name: "Confirm your password" });
    fireEvent.submit(form);
    fireEvent.submit(form);
    await waitFor(() => expect(calls.filter((c) => c.key === REVEAL)).toHaveLength(2));
    // Still waiting for the reveal: Confirm stays off and another submit does nothing.
    expect((screen.getByRole("button", { name: "Confirm" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.submit(form);
    act(() => answerReveal());
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(calls.filter((c) => c.key === "POST /api/session/login")).toHaveLength(1);
    expect(calls.filter((c) => c.key === REVEAL)).toHaveLength(2);
  });

  it("keeps asking when the password is wrong", async () => {
    stubFetch({
      [REVEAL]: () => Response.json({ code: "reauthentication_required" }, { status: 403 }),
      "POST /api/session/login": () => Response.json({ code: "invalid_credentials" }, { status: 401 }),
    });
    render(<RevealNumber path={PATH} label="x" ownAccount />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Show full number/ }));
    await user.type(await screen.findByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/email or password is incorrect/);
    expect(screen.getByLabelText("Password")).toBeTruthy();
  });

  it("asks to sign in again when there is no email to confirm with", async () => {
    account.value = { id: "me", email: null };
    stubFetch({ [REVEAL]: () => Response.json({ code: "reauthentication_required" }, { status: 403 }) });
    render(<RevealNumber path={PATH} label="x" ownAccount />);
    await userEvent.setup().click(screen.getByRole("button"));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(/Sign out and sign in again/));
  });

  it("shows a reauthentication refusal for someone else's account as an error", async () => {
    stubFetch({ [REVEAL]: () => Response.json({ code: "forbidden" }, { status: 403 }) });
    render(<RevealNumber path={PATH} label="x" />);
    await userEvent.setup().click(screen.getByRole("button"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/permission/);
  });
});
