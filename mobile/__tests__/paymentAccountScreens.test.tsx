import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton, AppState, type AppStateStatus } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { PaymentAccount, PaymentProvider } from "../src/api/paymentAccounts";
import { CLEAR_CLIPBOARD_MS } from "../src/data/clipboard";
import { REVEAL_SHOWN_MS } from "../src/ui/RevealNumber";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com" as string | null,
    display_name: "Ayesha",
    email_verified_at: "2026-12-01T00:00:00Z",
    last_active_workspace_id: null,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const mockConfirm = jest.fn(async (_password: string) => {});
jest.mock("../src/auth/confirmPassword", () => ({
  confirmPassword: (password: string) => mockConfirm(password),
}));

const mockClipboard = { setStringAsync: jest.fn(async (_value: string, _options?: unknown) => true) };
jest.mock("expo-clipboard", () => ({
  setStringAsync: (value: string, options?: unknown) => mockClipboard.setStringAsync(value, options),
}));

const MEEZAN: PaymentProvider = {
  id: "p-bank",
  code: "meezan",
  name: "Meezan Bank",
  kind: "bank",
  logo_key: null,
  account_number_pattern: "[0-9]{14}",
  iban_supported: true,
};
const JAZZ: PaymentProvider = {
  ...MEEZAN,
  id: "p-wallet",
  code: "jazzcash",
  name: "JazzCash",
  kind: "wallet",
  iban_supported: false,
};

function account(overrides: Partial<PaymentAccount> = {}): PaymentAccount {
  return {
    id: "a1",
    user_id: "u1",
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

const WALLET = account({
  id: "a2",
  provider: { id: JAZZ.id, code: JAZZ.code, name: JAZZ.name, kind: "wallet" },
  account_type: "mobile_wallet",
  masked_number: "•••• 4567",
  nickname: null,
  is_default: false,
  version: 1,
});
const FULL = { id: "a1", account_number: "0000001123456702", iban: "PK36SCBL0000001123456702" };
const MINE = "/me/payment-accounts";
const url = "/payment-accounts";

function calls(method: string, path: string) {
  return mockSession.authorized.mock.calls.filter(
    ([p, o]) => p === path && ((o as RequestOptions | undefined)?.method ?? "GET") === method,
  );
}

function serve(extra: Handler = () => undefined, items: PaymentAccount[] = [account(), WALLET]) {
  mockApi.handler = (path, options) => {
    const answer = extra(path, options);
    if (answer !== undefined) return answer;
    if (path === MINE && !options.method) return { items };
    if (path === "/payment-providers") return { items: [MEEZAN, JAZZ] };
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
  mockSession.authorized.mockClear();
  mockState.user.email = "ayesha@example.com";
});

describe("my payment accounts", () => {
  it("lists them masked, marking the default and deactivated ones", async () => {
    serve(undefined, [account(), WALLET, account({ id: "a3", is_default: false, status: "deactivated" })]);
    await renderRouter("src/app", { initialUrl: url });
    expect(await screen.findByText("Meezan Bank •••• 6702 · Salary · Default")).toBeTruthy();
    expect(screen.getByText("JazzCash •••• 4567")).toBeTruthy();
    expect(screen.getByText("Meezan Bank •••• 6702 · Salary (deactivated)")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Edit Meezan Bank •••• 6702" })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Make Meezan Bank •••• 6702 the default" })).toBeNull();
    expect(screen.getByRole("button", { name: "Make JazzCash •••• 4567 the default" })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Show full number of Meezan Bank •••• 6702" })).toHaveLength(2);
  });

  it("adds a wallet with its mobile number", async () => {
    serve((path, options) => (path === MINE && options.method === "POST" ? WALLET : undefined), []);
    await renderRouter("src/app", { initialUrl: "/payment-accounts/new" });
    await fireEvent.press(await screen.findByRole("radio", { name: "JazzCash" }));
    expect(screen.queryByLabelText("IBAN")).toBeNull();
    await fireEvent.press(screen.getByRole("button", { name: "Add account" }));
    expect(await screen.findByText("Enter at least 2 characters.")).toBeTruthy();
    expect(screen.getByText("Enter the mobile number.")).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Account title"), " Ayesha Khan ");
    await fireEvent.changeText(screen.getByLabelText("Mobile number"), "0300 1234567");
    await fireEvent.press(screen.getByRole("button", { name: "Add account" }));
    await waitFor(() => expect(calls("POST", MINE)).toHaveLength(1));
    expect(calls("POST", MINE)[0][1]).toMatchObject({
      body: { provider_id: "p-wallet", account_title: "Ayesha Khan", account_number: "0300 1234567" },
    });
  });

  it("adds a bank by its IBAN and shows the API's refusal", async () => {
    serve((path, options) => {
      if (path === MINE && options.method === "POST") throw new ApiError(422, "invalid_iban", null);
      return undefined;
    }, []);
    await renderRouter("src/app", { initialUrl: "/payment-accounts/new" });
    await fireEvent.press(await screen.findByRole("radio", { name: "Meezan Bank" }));
    await fireEvent.changeText(screen.getByLabelText("Account title"), "Ayesha Khan");
    await fireEvent.changeText(screen.getByLabelText("IBAN"), "PK36SCBL0000001123456702");
    await fireEvent.changeText(screen.getByLabelText("Nickname (optional)"), "Salary");
    await fireEvent.press(screen.getByRole("button", { name: "Add account" }));
    expect(await screen.findByText(/valid Pakistani IBAN/)).toBeTruthy();
    expect(calls("POST", MINE)[0][1]).toEqual({
      method: "POST",
      body: {
        provider_id: "p-bank",
        account_title: "Ayesha Khan",
        iban: "PK36SCBL0000001123456702",
        nickname: "Salary",
      },
    });
  });

  it("edits the title and clears the nickname with the version it read", async () => {
    serve((path, options) => (path === `${MINE}/a1` && options.method === "PATCH" ? account() : undefined));
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: "Edit Meezan Bank •••• 6702" }));
    await fireEvent.changeText(screen.getByLabelText("Account title"), "Ayesha K");
    await fireEvent.changeText(screen.getByLabelText("Nickname (optional)"), " ");
    await fireEvent.press(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PATCH", `${MINE}/a1`)).toHaveLength(1));
    expect(calls("PATCH", `${MINE}/a1`)[0][1]).toEqual({
      method: "PATCH",
      body: { account_title: "Ayesha K", nickname: null },
      ifMatch: '"3"',
    });
    await waitFor(() => expect(calls("GET", MINE)).toHaveLength(2));
  });

  it("makes one the default and deactivates one after confirming", async () => {
    serve((path, options) => (options.method === "POST" && path.startsWith(`${MINE}/a2/`) ? WALLET : undefined));
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: "Make JazzCash •••• 4567 the default" }));
    await waitFor(() => expect(calls("POST", `${MINE}/a2/set-default`)).toHaveLength(1));
    await fireEvent.press(screen.getByRole("button", { name: "Deactivate JazzCash •••• 4567" }));
    expect(calls("POST", `${MINE}/a2/deactivate`)).toHaveLength(0);
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      buttons.find((button) => button.text === "Deactivate")?.onPress?.();
    });
    await waitFor(() => expect(calls("POST", `${MINE}/a2/deactivate`)).toHaveLength(1));
  });
});

describe("revealing a number", () => {
  const button = "Show full number of Meezan Bank •••• 6702";

  it("shows it, copies it with the clipboard cleared a minute later, and hides it again", async () => {
    jest.useFakeTimers();
    serve((path, options) => (path === `${MINE}/a1/reveal` && options.method === "POST" ? FULL : undefined), [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(screen.getByText("PK36SCBL0000001123456702")).toBeTruthy();
    const copiedAt = Date.now();
    await fireEvent.press(screen.getByRole("button", { name: "Copy IBAN" }));
    expect(mockClipboard.setStringAsync).toHaveBeenLastCalledWith("PK36SCBL0000001123456702", {
      android: { isSensitive: true },
      ios: { localOnly: true, expiresAt: expect.any(Date) },
    });
    const options = mockClipboard.setStringAsync.mock.calls.at(-1)?.[1] as {
      ios: { expiresAt: Date };
    };
    expect(options.ios.expiresAt.getTime() - copiedAt).toBe(CLEAR_CLIPBOARD_MS);
    await act(async () => {
      jest.advanceTimersByTime(CLEAR_CLIPBOARD_MS);
    });
    expect(mockClipboard.setStringAsync).toHaveBeenLastCalledWith("", undefined);
    await act(async () => {
      jest.advanceTimersByTime(REVEAL_SHOWN_MS);
    });
    expect(screen.queryByText("0000001123456702")).toBeNull();
    expect(screen.getByRole("button", { name: button })).toBeTruthy();
  });

  it("hides it on Hide", async () => {
    serve((path) => (path === `${MINE}/a1/reveal` ? FULL : undefined), [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    await fireEvent.press(await screen.findByRole("button", { name: "Hide" }));
    expect(screen.queryByText("0000001123456702")).toBeNull();
  });

  it("hides it when the app goes to the background", async () => {
    const listeners: ((state: AppStateStatus) => void)[] = [];
    jest.spyOn(AppState, "addEventListener").mockImplementation((_type, listener) => {
      listeners.push(listener as (state: AppStateStatus) => void);
      return { remove: () => undefined } as ReturnType<typeof AppState.addEventListener>;
    });
    serve((path) => (path === `${MINE}/a1/reveal` ? FULL : undefined), [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    await act(async () => {
      listeners.forEach((listener) => listener("inactive"));
    });
    expect(screen.getByText("0000001123456702")).toBeTruthy();
    await act(async () => {
      listeners.forEach((listener) => listener("background"));
    });
    expect(screen.queryByText("0000001123456702")).toBeNull();
  });

  it("shows the API's rate limit", async () => {
    serve((path) => {
      if (path === `${MINE}/a1/reveal`) throw new ApiError(429, "reveal_rate_limited", null);
      return undefined;
    }, [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    expect(await screen.findByText(/too many full account numbers/)).toBeTruthy();
  });

  it("asks for the password when it needs a recent sign-in, then reveals once", async () => {
    let confirmed = false;
    mockConfirm.mockImplementation(async () => {
      confirmed = true;
    });
    serve((path) => {
      if (path !== `${MINE}/a1/reveal`) return undefined;
      if (!confirmed) throw new ApiError(403, "reauthentication_required", null);
      return FULL;
    }, [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    await fireEvent.changeText(await screen.findByLabelText("Password"), "correct horse");
    const confirm = screen.getByRole("button", { name: "Confirm" });
    await act(async () => {
      fireEvent.press(confirm);
      fireEvent.press(confirm);
    });
    expect(await screen.findByText("0000001123456702")).toBeTruthy();
    expect(mockConfirm).toHaveBeenCalledTimes(1);
    expect(mockConfirm).toHaveBeenCalledWith("correct horse");
    expect(calls("POST", `${MINE}/a1/reveal`)).toHaveLength(2);
  });

  it("keeps asking when the password is wrong", async () => {
    mockConfirm.mockRejectedValue(new ApiError(401, "invalid_credentials", null));
    serve((path) => {
      if (path === `${MINE}/a1/reveal`) throw new ApiError(403, "reauthentication_required", null);
      return undefined;
    }, [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    await fireEvent.changeText(await screen.findByLabelText("Password"), "wrong");
    await fireEvent.press(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("The email or password is incorrect.")).toBeTruthy();
    expect(screen.getByLabelText("Password")).toBeTruthy();
    expect(calls("POST", `${MINE}/a1/reveal`)).toHaveLength(1);
  });

  it("asks to sign in again when there is no email to confirm with", async () => {
    mockState.user.email = null;
    serve((path) => {
      if (path === `${MINE}/a1/reveal`) throw new ApiError(403, "reauthentication_required", null);
      return undefined;
    }, [account()]);
    await renderRouter("src/app", { initialUrl: url });
    await fireEvent.press(await screen.findByRole("button", { name: button }));
    expect(await screen.findByText("Sign out and sign in again to see the full number.")).toBeTruthy();
  });
});
