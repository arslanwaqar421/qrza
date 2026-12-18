import { fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import { ApiError } from "../src/api/errors";
import type { SessionState } from "../src/auth/session";

// A stand-in for the app's one session, driven by each test.
const mockSession = (() => {
  let state: SessionState = { status: "signedOut" };
  const listeners = new Set<() => void>();
  return {
    getState: () => state,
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
    signIn: jest.fn(async () => {}),
    register: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
    signOutEverywhere: jest.fn(async () => {}),
  };
})();

jest.mock("../src/auth/session", () => ({ session: mockSession }));

const user = {
  id: "u1",
  email: "ayesha@example.com",
  display_name: "Ayesha",
  email_verified_at: null,
  last_active_workspace_id: null,
};

beforeEach(() => {
  mockSession.set({ status: "signedOut" });
});

describe("routing by session", () => {
  it("sends a signed-out person to sign in", async () => {
    await renderRouter("src/app", { initialUrl: "/" });
    expect(screen).toHavePathname("/sign-in");
    expect(mockSession.restore).toHaveBeenCalled();
  });

  it("keeps a signed-in person out of the sign-in screen", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    expect(screen).toHavePathname("/");
    expect(screen.getByText("Salaam, Ayesha")).toBeTruthy();
  });

  it("offers a retry when the API cannot be reached at start", async () => {
    mockSession.set({ status: "unreachable" });
    await renderRouter("src/app", { initialUrl: "/" });
    await fireEvent.press(screen.getByRole("button", { name: "Try again" }));
    expect(mockSession.restore).toHaveBeenCalledTimes(2);
  });
});

describe("sign in", () => {
  it("checks the form before sending", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your email.")).toBeTruthy();
    expect(screen.getByText("Enter your password.")).toBeTruthy();
    expect(mockSession.signIn).not.toHaveBeenCalled();
  });

  it("signs in with a normalised email", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "  Ayesha@Example.com ");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() =>
      expect(mockSession.signIn).toHaveBeenCalledWith("ayesha@example.com", "correct horse battery"),
    );
  });

  it("shows a plain message when the password is wrong", async () => {
    mockSession.signIn.mockRejectedValueOnce(
      new ApiError(401, "invalid_credentials", "server words"),
    );
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "wrong");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("The email or password is incorrect.")).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
  });

  it("moves to the app once signed in", async () => {
    mockSession.signIn.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedIn", user });
    });
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Salaam, Ayesha")).toBeTruthy();
  });
});

describe("sign up", () => {
  it("asks for a long enough password and a name", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "short");
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Use at least 10 characters.")).toBeTruthy();
    expect(screen.getByText("Enter your name.")).toBeTruthy();
    expect(mockSession.register).not.toHaveBeenCalled();
  });

  it("creates the account with a trimmed name", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fireEvent.changeText(screen.getByLabelText("Your name"), "  Ayesha Khan ");
    await fireEvent.changeText(screen.getByLabelText("Email"), "Ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() =>
      expect(mockSession.register).toHaveBeenCalledWith(
        "ayesha@example.com",
        "correct horse battery",
        "Ayesha Khan",
      ),
    );
  });

  it("puts the API's field errors under their fields", async () => {
    mockSession.register.mockRejectedValueOnce(
      new ApiError(422, "validation_failed", null, [
        { pointer: "/email", message: "must be a valid email address" },
      ]),
    );
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fireEvent.changeText(screen.getByLabelText("Your name"), "Ayesha");
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("must be a valid email address")).toBeTruthy();
  });
});

describe("account", () => {
  it("signs out", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await fireEvent.press(screen.getByRole("button", { name: "Sign out" }));
    expect(mockSession.signOut).toHaveBeenCalled();
  });
});
