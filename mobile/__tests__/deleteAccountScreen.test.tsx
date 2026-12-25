import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError, NetworkError } from "../src/api/errors";
import type { SessionState } from "../src/auth/session";

const mockSession = (() => {
  let state: SessionState = { status: "signedOut" };
  const listeners = new Set<() => void>();
  return {
    getState: () => state,
    onSignOut: () => () => {},
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    set(next: SessionState) {
      state = next;
      listeners.forEach((listener) => listener());
    },
    restore: jest.fn(async () => {}),
    refreshUser: jest.fn(async () => {}),
    requestDeletion: jest.fn(async () => "2027-01-24T10:00:00Z"),
    authorized: jest.fn(async () => ({ data: [], next_cursor: null })),
  };
})();
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockConfirmPassword = jest.fn(async (_password: string) => {});
jest.mock("../src/auth/confirmPassword", () => ({
  confirmPassword: (password: string) => mockConfirmPassword(password),
}));

const user = {
  id: "u1",
  email: "ayesha@example.com",
  display_name: "Ayesha",
  email_verified_at: null,
  last_active_workspace_id: null,
};

let alert: jest.SpyInstance;

beforeEach(async () => {
  alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
  mockSession.requestDeletion.mockReset().mockImplementation(async () => {
    mockSession.set({ status: "signedOut" });
    return "2027-01-24T10:00:00Z";
  });
  mockConfirmPassword.mockClear();
  mockSession.set({ status: "signedIn", user });
  await renderRouter("src/app", { initialUrl: "/delete-account" });
});

afterEach(() => jest.restoreAllMocks());

/** Press "Request deletion" and return the dialog's destructive button. */
async function ask(): Promise<AlertButton> {
  await fireEvent.press(screen.getByRole("button", { name: "Request deletion" }));
  const buttons = (alert.mock.calls.at(-1)?.[2] ?? []) as AlertButton[];
  return buttons.find((button) => button.style === "destructive") as AlertButton;
}

it("explains what happens and sends nothing before the person confirms", async () => {
  expect(screen.getByText(/30 days to change your mind/)).toBeTruthy();
  expect(screen.getByText(/"Deleted user"/)).toBeTruthy();
  expect(screen.getByText(/stay for the other people/)).toBeTruthy();
  await ask();
  expect(mockSession.requestDeletion).not.toHaveBeenCalled();
});

it("sends one request for a double press, then lands on sign-in with the date", async () => {
  const yes = await ask();
  await act(async () => {
    yes.onPress?.();
    yes.onPress?.();
  });
  expect(mockSession.requestDeletion).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(screen).toHavePathname("/sign-in"));
  expect(alert.mock.calls.at(-1)?.[0]).toBe("Deletion requested");
  expect(alert.mock.calls.at(-1)?.[1]).toMatch(/2027.*Sign in before then to cancel/);
});

it.each([
  [new ApiError(409, "member_has_open_balances", "x"), /Settle all your balances/],
  [new ApiError(409, "last_owner", "x"), /Hand it over to someone else or archive it/],
  [new NetworkError(), /Can't reach QRZA/],
])("explains a refusal and stays signed in (%s)", async (error, words) => {
  mockSession.requestDeletion.mockReset().mockRejectedValueOnce(error);
  const yes = await ask();
  await act(async () => yes.onPress?.());
  expect(await screen.findByText(words)).toBeTruthy();
  expect(screen).toHavePathname("/delete-account");
  expect(screen.getByRole("button", { name: "Request deletion" })).toBeEnabled();
});

it("asks for the password when the sign-in is old, then goes on", async () => {
  mockSession.requestDeletion.mockRejectedValueOnce(
    new ApiError(403, "reauthentication_required", "x"),
  );
  const yes = await ask();
  await act(async () => yes.onPress?.());
  expect(await screen.findByText(/sign in with Google and come back/)).toBeTruthy();
  await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
  await fireEvent.press(screen.getByRole("button", { name: "Confirm" }));
  expect(mockConfirmPassword).toHaveBeenCalledWith("correct horse battery");
  await waitFor(() => expect(screen).toHavePathname("/sign-in"));
  expect(mockSession.requestDeletion).toHaveBeenCalledTimes(2);
});
