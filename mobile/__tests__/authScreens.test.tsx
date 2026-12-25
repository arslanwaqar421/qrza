import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { AccessibilityInfo, Alert, type AlertButton } from "react-native";

import { ApiError, NetworkError } from "../src/api/errors";
import { GoogleSignInError } from "../src/auth/google";
import type { SessionState } from "../src/auth/session";
import { emptyHome } from "./emptyHome";

// A stand-in for the app's one session, driven by each test.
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
    signIn: jest.fn(async () => {}),
    reactivate: jest.fn(async (_ticket: string) => {}),
    cancelDeletion: jest.fn(async (_ticket: string) => {}),
    register: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
    signOutEverywhere: jest.fn(async () => {}),
    // The home screen lists workspaces; none here.
    authorized: jest.fn(async () => ({ ...emptyHome, data: [], next_cursor: null })),
  };
})();

jest.mock("../src/auth/session", () => ({ session: mockSession }));

const mockGoogle = { clientId: null as string | null, signIn: jest.fn() };
jest.mock("../src/auth/google", () => ({
  GoogleSignInError: class GoogleSignInError extends Error {},
  googleClientId: () => mockGoogle.clientId,
  signInWithGoogle: () => mockGoogle.signIn(),
}));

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

afterEach(() => {
  jest.restoreAllMocks();
});

function pending() {
  let release: () => void = () => {};
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

/** Press Enter twice in a row, before the first send has finished or re-rendered. */
async function submitTwiceWithoutWaiting(input: { props: { onSubmitEditing?: () => void } }) {
  await act(async () => {
    input.props.onSubmitEditing?.();
    input.props.onSubmitEditing?.();
  });
}

/** Press "Sign out everywhere", then the alert's destructive button. */
async function confirmSignOutEverywhere() {
  const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
  await fireEvent.press(screen.getByRole("button", { name: "Sign out everywhere" }));
  const buttons = (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
  const destructive = buttons.find((button) => button.style === "destructive");
  expect(destructive).toBeDefined();
  await act(async () => {
    destructive?.onPress?.();
  });
}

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

  it("loads home right after signing in", async () => {
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await act(async () => mockSession.set({ status: "signedIn", user }));
    expect(screen).toHavePathname("/");
    expect(await screen.findByText(/No groups yet/)).toBeTruthy();
  });

  it("sends a signed-out deep link to the account screen to sign in", async () => {
    await renderRouter("src/app", { initialUrl: "/account" });
    expect(screen).toHavePathname("/sign-in");
  });

  it("keeps a signed-in person out of the sign-up screen", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    expect(screen).toHavePathname("/");
  });

  it("signs out from the start-up error screen", async () => {
    mockSession.set({ status: "unreachable" });
    await renderRouter("src/app", { initialUrl: "/" });
    await fireEvent.press(screen.getByRole("button", { name: "Sign out" }));
    expect(mockSession.signOut).toHaveBeenCalled();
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

  describe("with Google", () => {
    const GOOGLE = "Continue with Google";

    beforeEach(() => {
      mockGoogle.clientId = "123-abc.apps.googleusercontent.com";
      mockGoogle.signIn.mockReset();
    });

    afterEach(() => {
      mockGoogle.clientId = null;
    });

    it("is not offered without a client id for this build", async () => {
      mockGoogle.clientId = null;
      await renderRouter("src/app", { initialUrl: "/sign-in" });
      expect(screen.queryByRole("button", { name: GOOGLE })).toBeNull();
    });

    it("signs in, and says nothing when Google's page is closed", async () => {
      mockGoogle.signIn.mockResolvedValueOnce("cancelled").mockResolvedValueOnce("signedIn");
      await renderRouter("src/app", { initialUrl: "/sign-in" });
      await fireEvent.press(screen.getByRole("button", { name: GOOGLE }));
      await waitFor(() => expect(mockGoogle.signIn).toHaveBeenCalledTimes(1));
      expect(screen.queryByRole("alert")).toBeNull();
      await fireEvent.press(screen.getByRole("button", { name: GOOGLE }));
      await waitFor(() => expect(mockGoogle.signIn).toHaveBeenCalledTimes(2));
    });

    it.each([
      [
        new ApiError(409, "account_exists_link_required", "server words"),
        "An account with this email already exists. Sign in with your password, then link Google from the Account screen.",
      ],
      [
        new ApiError(403, "email_not_verified", "server words"),
        "Google hasn't verified this email address, so it can't be used to sign in. Verify it with Google, or sign in with your password.",
      ],
      [new ApiError(401, "oauth_failed", "server words"), "Signing in with Google didn't work. Try again."],
      [new ApiError(503, "service_unavailable", null), "QRZA is busy right now. Try again shortly."],
      [new GoogleSignInError(), "Signing in with Google didn't work. Try again."],
    ])("explains %s in plain words", async (error, message) => {
      mockGoogle.signIn.mockRejectedValueOnce(error);
      await renderRouter("src/app", { initialUrl: "/sign-in" });
      await fireEvent.press(screen.getByRole("button", { name: GOOGLE }));
      expect(await screen.findByText(message)).toBeTruthy();
      expect(screen.queryByText("server words")).toBeNull();
    });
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
    expect(screen.getByLabelText("Password").props.value).toBe("");
  });

  it("says when QRZA can't be reached, and announces it", async () => {
    const announce = jest.spyOn(AccessibilityInfo, "announceForAccessibility");
    mockSession.signIn.mockRejectedValueOnce(new NetworkError());
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    const message = "Can't reach QRZA. Check your connection and try again.";
    expect(await screen.findByText(message)).toBeTruthy();
    expect(announce).toHaveBeenCalledWith(message);
    expect(screen.getByLabelText("Password").props.value).toBe("correct horse battery");
  });

  it("sends once while a sign-in is in flight", async () => {
    const gate = pending();
    mockSession.signIn.mockImplementationOnce(() => gate.promise);
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    const password = screen.getByLabelText("Password");
    await fireEvent.changeText(password, "correct horse battery");
    await submitTwiceWithoutWaiting(password);
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    expect(mockSession.signIn).toHaveBeenCalledTimes(1);
    await act(async () => gate.release());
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

describe("reactivating a deactivated account", () => {
  const TICKET = "ticket-123";
  const deactivated = () => {
    const error = new ApiError(409, "account_deactivated", "x", [], null, TICKET);
    return error;
  };

  async function signInWithPassword() {
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
  }

  /** The prompt's buttons, once it is shown. */
  async function promptButtons(alert: jest.SpyInstance): Promise<AlertButton[]> {
    await waitFor(() => expect(alert).toHaveBeenCalledTimes(1));
    expect(alert.mock.calls[0]?.[0]).toBe("Reactivate your account?");
    return (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
  }

  it("asks, then reactivates with the ticket and moves to the app", async () => {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockSession.signIn.mockRejectedValueOnce(deactivated());
    mockSession.reactivate.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedIn", user });
    });
    await signInWithPassword();
    const buttons = await promptButtons(alert);
    expect(mockSession.reactivate).not.toHaveBeenCalled();
    await act(async () => {
      buttons.find((button) => button.text === "Reactivate")?.onPress?.();
    });
    expect(mockSession.reactivate).toHaveBeenCalledWith(TICKET);
    await waitFor(() => expect(screen).toHavePathname("/"));
  });

  it("drops the ticket when the prompt is cancelled", async () => {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockSession.signIn.mockRejectedValueOnce(deactivated());
    await signInWithPassword();
    const buttons = await promptButtons(alert);
    expect(buttons.find((button) => button.style === "cancel")?.onPress).toBeUndefined();
    expect(mockSession.reactivate).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("asks to sign in again when the ticket has expired", async () => {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockSession.signIn.mockRejectedValueOnce(deactivated());
    mockSession.reactivate.mockRejectedValueOnce(new ApiError(410, "token_invalid", "x"));
    await signInWithPassword();
    const buttons = await promptButtons(alert);
    await act(async () => {
      buttons.find((button) => button.text === "Reactivate")?.onPress?.();
    });
    expect(await screen.findByText("That took too long. Sign in again.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
    expect(screen).toHavePathname("/sign-in");
  });

  it("offers the same prompt after Google sign-in", async () => {
    mockGoogle.clientId = "123-abc.apps.googleusercontent.com";
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockGoogle.signIn.mockRejectedValueOnce(deactivated());
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.press(screen.getByRole("button", { name: "Continue with Google" }));
    const buttons = await promptButtons(alert);
    await act(async () => {
      buttons.find((button) => button.text === "Reactivate")?.onPress?.();
    });
    expect(mockSession.reactivate).toHaveBeenCalledWith(TICKET);
    mockGoogle.clientId = null;
  });
});

describe("cancelling a requested deletion", () => {
  const TICKET = "ticket-456";
  const leaving = () =>
    new ApiError(409, "account_deletion_requested", "x", [], null, null, {
      ticket: TICKET,
      deletionAt: "2027-01-24T10:00:00Z",
    });

  async function promptAfterPassword(): Promise<AlertButton[]> {
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockSession.signIn.mockRejectedValueOnce(leaving());
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
    await fireEvent.press(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(alert).toHaveBeenCalledTimes(1));
    expect(alert.mock.calls[0]?.[0]).toBe("Keep your account?");
    expect(alert.mock.calls[0]?.[1]).toMatch(/will be deleted on .*2027/);
    return (alert.mock.calls[0]?.[2] ?? []) as AlertButton[];
  }

  async function choose(buttons: AlertButton[], name: string) {
    await act(async () => {
      buttons.find((button) => button.text === name)?.onPress?.();
    });
  }

  beforeEach(() => mockSession.cancelDeletion.mockClear());

  it("cancels it with the ticket and moves to the app", async () => {
    const buttons = await promptAfterPassword();
    expect(mockSession.cancelDeletion).not.toHaveBeenCalled();
    mockSession.cancelDeletion.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedIn", user });
    });
    await choose(buttons, "Cancel deletion");
    expect(mockSession.cancelDeletion).toHaveBeenCalledWith(TICKET);
    await waitFor(() => expect(screen).toHavePathname("/"));
  });

  it("leaves the form usable on Not now", async () => {
    const buttons = await promptAfterPassword();
    await choose(buttons, "Not now");
    expect(mockSession.cancelDeletion).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("asks to sign in again when the ticket has expired", async () => {
    const buttons = await promptAfterPassword();
    mockSession.cancelDeletion.mockRejectedValueOnce(new ApiError(410, "token_invalid", "x"));
    await choose(buttons, "Cancel deletion");
    expect(await screen.findByText("That took too long. Sign in again.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("offers it after Google sign-in too", async () => {
    mockGoogle.clientId = "123-abc.apps.googleusercontent.com";
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    mockGoogle.signIn.mockRejectedValueOnce(leaving());
    await renderRouter("src/app", { initialUrl: "/sign-in" });
    await fireEvent.press(screen.getByRole("button", { name: "Continue with Google" }));
    await waitFor(() => expect(alert).toHaveBeenCalledTimes(1));
    await choose((alert.mock.calls[0]?.[2] ?? []) as AlertButton[], "Cancel deletion");
    expect(mockSession.cancelDeletion).toHaveBeenCalledWith(TICKET);
    mockGoogle.clientId = null;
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

  async function fillSignUp() {
    await fireEvent.changeText(screen.getByLabelText("Your name"), "Ayesha");
    await fireEvent.changeText(screen.getByLabelText("Email"), "ayesha@example.com");
    await fireEvent.changeText(screen.getByLabelText("Password"), "correct horse battery");
  }

  it("marks the field the API refused, in the app's own words", async () => {
    const serverText = "Value error, must be a valid email address";
    mockSession.register.mockRejectedValueOnce(
      new ApiError(422, "validation_failed", null, [{ pointer: "/email", message: serverText }]),
    );
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fillSignUp();
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Enter a valid email, like name@example.com.")).toBeTruthy();
    expect(screen.queryByText(serverText)).toBeNull();
    expect(screen.getByText("Some details aren't right. Check the form and try again.")).toBeTruthy();
  });

  it("shows a refused name under \"Your name\"", async () => {
    mockSession.register.mockRejectedValueOnce(
      new ApiError(422, "validation_failed", null, [
        { pointer: "/display_name", message: "Value error, bad name" },
      ]),
    );
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fillSignUp();
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    const words = "Use at most 60 characters, without hidden characters.";
    expect(await screen.findByText(words)).toBeTruthy();
    expect(screen.getByLabelText("Your name").props.accessibilityHint).toBe(words);
    expect(screen.queryByText("Value error, bad name")).toBeNull();
  });

  it("says when the email can't be used", async () => {
    mockSession.register.mockRejectedValueOnce(new ApiError(409, "email_unavailable", "taken"));
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fillSignUp();
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("This email can't be used to create an account.")).toBeTruthy();
    expect(screen.queryByText("taken")).toBeNull();
  });

  it("sends once while a sign-up is in flight", async () => {
    const gate = pending();
    mockSession.register.mockImplementationOnce(() => gate.promise);
    await renderRouter("src/app", { initialUrl: "/sign-up" });
    await fillSignUp();
    const password = screen.getByLabelText("Password");
    await submitTwiceWithoutWaiting(password);
    await fireEvent.press(screen.getByRole("button", { name: "Create account" }));
    expect(mockSession.register).toHaveBeenCalledTimes(1);
    await act(async () => gate.release());
  });
});

describe("account", () => {
  it("signs out", async () => {
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await fireEvent.press(screen.getByRole("button", { name: "Sign out" }));
    expect(mockSession.signOut).toHaveBeenCalled();
  });

  it("leaves the account screen once signed out", async () => {
    mockSession.signOut.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedOut" });
    });
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    expect(screen.getByText("ayesha@example.com")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen).toHavePathname("/sign-in"));
    expect(screen.queryByText("ayesha@example.com")).toBeNull();
  });

  it("signs out everywhere after confirming", async () => {
    mockSession.signOutEverywhere.mockImplementationOnce(async () => {
      mockSession.set({ status: "signedOut" });
    });
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await confirmSignOutEverywhere();
    expect(mockSession.signOutEverywhere).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen).toHavePathname("/sign-in"));
  });

  it("stays on the account screen and says so when signing out everywhere fails", async () => {
    mockSession.signOutEverywhere.mockRejectedValueOnce(new NetworkError());
    mockSession.set({ status: "signedIn", user });
    await renderRouter("src/app", { initialUrl: "/account" });
    await confirmSignOutEverywhere();
    expect(
      await screen.findByText(
        "Couldn't sign out your other devices. Check your connection and try again.",
      ),
    ).toBeTruthy();
    expect(screen).toHavePathname("/account");
    expect(screen.getByRole("button", { name: "Sign out everywhere" })).toBeEnabled();
  });
});
