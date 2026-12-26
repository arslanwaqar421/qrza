// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { PaymentAccount, PaymentProvider } from "@/lib/client/types";

import { PaymentAccounts } from "../payment-accounts";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", email: "ayesha@example.pk" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const LIST = "GET /api/bff/me/payment-accounts";
const PROVIDERS = "GET /api/bff/payment-providers";

const MEEZAN: PaymentProvider = {
  id: "p-bank",
  code: "meezan",
  name: "Meezan Bank",
  kind: "bank",
  logo_key: null,
  account_number_pattern: "[0-9]{14}",
  iban_supported: true,
};
const JAZZ: PaymentProvider = { ...MEEZAN, id: "p-wallet", code: "jazzcash", name: "JazzCash", kind: "wallet", iban_supported: false };

function account(overrides: Partial<PaymentAccount> = {}): PaymentAccount {
  return {
    id: "a1",
    user_id: "me",
    provider: { id: MEEZAN.id, code: MEEZAN.code, name: MEEZAN.name, kind: "bank" },
    account_type: "bank_account",
    account_title: "Ayesha Khan",
    masked_number: "•••• 6702",
    last4: "6702",
    has_iban: true,
    nickname: "Salary",
    is_default: true,
    status: "active",
    version: 3,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    ...overrides,
  };
}

const SECOND = account({
  id: "a2",
  provider: { id: JAZZ.id, code: JAZZ.code, name: JAZZ.name, kind: "wallet" },
  account_type: "mobile_wallet",
  masked_number: "•••• 4567",
  nickname: null,
  is_default: false,
  version: 1,
});

describe("payment accounts", () => {
  it("lists accounts masked, with the default and deactivated ones marked", async () => {
    stubFetch({
      [LIST]: () =>
        Response.json({ items: [account(), SECOND, account({ id: "a3", is_default: false, status: "deactivated" })] }),
    });
    render(<PaymentAccounts />);
    const items = await screen.findAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0].textContent).toContain("Meezan Bank •••• 6702");
    expect(items[0].textContent).toContain("Default");
    expect(within(items[0]).queryByRole("button", { name: "Make default" })).toBeNull();
    expect(within(items[1]).getByRole("button", { name: "Make default" })).toBeTruthy();
    expect(items[2].textContent).toContain("(deactivated)");
    expect(within(items[2]).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(items[2]).getByRole("button", { name: /Show full number/ })).toBeTruthy();
  });

  it("adds a wallet with its mobile number and no IBAN", async () => {
    const calls = stubFetch({
      [LIST]: () => Response.json({ items: [] }),
      [PROVIDERS]: () => Response.json({ items: [MEEZAN, JAZZ] }),
      "POST /api/bff/me/payment-accounts": () => Response.json(SECOND, { status: 201 }),
    });
    render(<PaymentAccounts />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add a payment account" }));
    await waitFor(() => expect(screen.getByRole("option", { name: "JazzCash" })).toBeTruthy());
    await user.selectOptions(screen.getByLabelText("Bank or wallet"), "p-wallet");
    expect(screen.queryByLabelText("IBAN")).toBeNull();
    await user.type(screen.getByLabelText(/Account title/), "Ayesha Khan");
    await user.type(screen.getByLabelText("Mobile number"), "03001234567");
    await user.click(screen.getByRole("button", { name: "Add account" }));
    await waitFor(() => expect(calls.filter((c) => c.key === LIST)).toHaveLength(2));
    expect(calls.find((c) => c.key === "POST /api/bff/me/payment-accounts")?.body).toEqual({
      provider_id: "p-wallet",
      account_title: "Ayesha Khan",
      account_number: "03001234567",
    });
  });

  it("adds a bank with its IBAN and shows the API's refusal", async () => {
    const calls = stubFetch({
      [LIST]: () => Response.json({ items: [] }),
      [PROVIDERS]: () => Response.json({ items: [MEEZAN, JAZZ] }),
      "POST /api/bff/me/payment-accounts": () => Response.json({ code: "invalid_iban" }, { status: 422 }),
    });
    render(<PaymentAccounts />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add a payment account" }));
    await waitFor(() => expect(screen.getByRole("option", { name: "Meezan Bank" })).toBeTruthy());
    await user.selectOptions(screen.getByLabelText("Bank or wallet"), "p-bank");
    await user.type(screen.getByLabelText(/Account title/), "Ayesha Khan");
    await user.type(screen.getByLabelText("IBAN"), "PK36 SCBL 0000 0011 2345 6702");
    await user.type(screen.getByLabelText("Nickname (optional)"), "Salary");
    await user.click(screen.getByRole("button", { name: "Add account" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/valid Pakistani IBAN/);
    expect(calls.find((c) => c.key === "POST /api/bff/me/payment-accounts")?.body).toEqual({
      provider_id: "p-bank",
      account_title: "Ayesha Khan",
      iban: "PK36 SCBL 0000 0011 2345 6702",
      nickname: "Salary",
    });
  });

  it("edits the title and clears the nickname with the account's version", async () => {
    let ifMatch: string | null = null;
    const calls = stubFetch({
      [LIST]: () => Response.json({ items: [account()] }),
      "PATCH /api/bff/me/payment-accounts/a1": (init) => {
        ifMatch = new Headers(init.headers).get("If-Match");
        return Response.json(account({ account_title: "Ayesha K", nickname: null, version: 4 }));
      },
    });
    render(<PaymentAccounts />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const title = screen.getByLabelText("Account title");
    await user.clear(title);
    await user.type(title, "Ayesha K");
    await user.clear(screen.getByLabelText("Nickname (optional)"));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.filter((c) => c.key === LIST)).toHaveLength(2));
    expect(ifMatch).toBe('"3"');
    expect(calls.find((c) => c.key === "PATCH /api/bff/me/payment-accounts/a1")?.body).toEqual({
      account_title: "Ayesha K",
      nickname: null,
    });
  });

  it("makes an account the default and deactivates one after confirming", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [LIST]: () => Response.json({ items: [account(), SECOND] }),
      "POST /api/bff/me/payment-accounts/a2/set-default": () => Response.json(SECOND),
      "POST /api/bff/me/payment-accounts/a2/deactivate": () => Response.json(SECOND),
    });
    render(<PaymentAccounts />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Make default" }));
    await waitFor(() => expect(calls.map((c) => c.key)).toContain("POST /api/bff/me/payment-accounts/a2/set-default"));
    const items = screen.getAllByRole("listitem");
    await user.click(within(items[1]).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(calls.map((c) => c.key)).toContain("POST /api/bff/me/payment-accounts/a2/deactivate"));
    expect(dialogs.confirm).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Deactivate JazzCash •••• 4567?" }),
    );
  });

  it("does not deactivate when the confirmation is cancelled", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch({ [LIST]: () => Response.json({ items: [account()] }) });
    render(<PaymentAccounts />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Deactivate" }));
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });
});
