import { fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import { GoogleSignInError } from "../src/auth/google";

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

const mockGoogle = { clientId: "123-abc.apps.googleusercontent.com" as string | null, request: jest.fn() };
jest.mock("../src/auth/google", () => {
  const actual = jest.requireActual("../src/auth/google");
  return {
    ...actual,
    googleClientId: () => mockGoogle.clientId,
    requestGoogleCredential: () => mockGoogle.request(),
  };
});

const IDENTITY = { provider: "google", provider_email: "ayesha@gmail.com", linked_at: "2026-12-20T10:00:00Z" };
const CREDENTIAL = { idToken: "id.token", nonce: "nonce" };
const IDENTITIES = "/auth/identities";
const GOOGLE = "/auth/identities/google";

let linked: boolean;
let hasPassword: boolean;
let calls: { path: string; method: string | undefined; body: unknown }[];

beforeEach(() => {
  jest.clearAllMocks();
  mockGoogle.clientId = "123-abc.apps.googleusercontent.com";
  mockGoogle.request.mockResolvedValue(CREDENTIAL);
  linked = false;
  hasPassword = true;
  calls = [];
  mockApi.handler = (path, options) => {
    calls.push({ path, method: options.method, body: options.body });
    if (path === IDENTITIES && !options.method) {
      return { items: linked ? [IDENTITY] : [], has_password: hasPassword };
    }
    if (path === IDENTITIES && options.method === "POST") {
      linked = true;
      return IDENTITY;
    }
    if (path === GOOGLE && options.method === "DELETE") {
      linked = false;
      return undefined;
    }
    throw new Error(`unexpected ${path}`);
  };
});

const changes = () => calls.filter((c) => c.method !== undefined);

async function open() {
  await renderRouter("src/app", { initialUrl: "/google-sign-in" });
}
const press = (name: string) => fireEvent.press(screen.getByRole("button", { name }));

function lastAlertButtons(alert: jest.SpyInstance): AlertButton[] {
  return alert.mock.calls[alert.mock.calls.length - 1][2] as AlertButton[];
}

describe("Google sign-in screen", () => {
  it("opens from the Account screen", async () => {
    await renderRouter("src/app", { initialUrl: "/account" });
    await press("Google sign-in");
    expect(await screen.findByText("Google isn't linked to your account.")).toBeTruthy();
  });

  it("shows the linked email and date with an Unlink button", async () => {
    linked = true;
    await open();
    expect(await screen.findByText("ayesha@gmail.com")).toBeTruthy();
    expect(screen.getByText(/^Linked on /)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unlink Google" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Google" })).toBeNull();
  });

  it("offers Link Google when nothing is linked", async () => {
    await open();
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
  });

  it("has no Link button without a client id, and says why", async () => {
    mockGoogle.clientId = null;
    await open();
    expect(await screen.findByText(/isn't available in this version of the app/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Google" })).toBeNull();
  });

  it("still allows unlinking without a client id", async () => {
    mockGoogle.clientId = null;
    linked = true;
    await open();
    expect(await screen.findByRole("button", { name: "Unlink Google" })).toBeTruthy();
  });

  it("links, then shows the new state", async () => {
    await open();
    await press("Link Google");
    expect(await screen.findByText("Google linked.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Unlink Google" })).toBeTruthy();
    expect(changes()).toEqual([
      { path: IDENTITIES, method: "POST", body: { provider: "google", id_token: "id.token", nonce: "nonce" } },
    ]);
  });

  it("says nothing when Google's page is closed", async () => {
    mockGoogle.request.mockResolvedValue("cancelled");
    await open();
    await press("Link Google");
    await waitFor(() => expect(mockGoogle.request).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(changes()).toEqual([]);
    expect(screen.getByRole("button", { name: "Link Google" })).toBeTruthy();
  });

  it("sends one request on a double press", async () => {
    let release: (value: unknown) => void = () => {};
    mockGoogle.request.mockReturnValue(new Promise((resolve) => (release = resolve)));
    await open();
    const button = await screen.findByRole("button", { name: "Link Google" });
    await fireEvent.press(button);
    await fireEvent.press(button);
    release(CREDENTIAL);
    expect(await screen.findByText("Google linked.")).toBeTruthy();
    expect(mockGoogle.request).toHaveBeenCalledTimes(1);
    expect(changes()).toHaveLength(1);
  });

  it("unlinks only after the person confirms", async () => {
    linked = true;
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await open();
    await press("Unlink Google");
    const buttons = lastAlertButtons(alert);
    await buttons.find((b) => b.style === "cancel")?.onPress?.();
    expect(changes()).toEqual([]);
    await press("Unlink Google");
    await lastAlertButtons(alert).find((b) => b.text === "Unlink Google")?.onPress?.();
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
    expect(changes()).toEqual([{ path: GOOGLE, method: "DELETE", body: undefined }]);
    alert.mockRestore();
  });

  it("disables Unlink and explains when there is no password", async () => {
    linked = true;
    hasPassword = false;
    await open();
    expect(await screen.findByText(/only way to sign in/)).toBeTruthy();
    expect(screen.getByText(/Forgot your password\?/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unlink Google" }).props.accessibilityState).toMatchObject({
      disabled: true,
    });
  });

  it("explains a 409 last_sign_in_method", async () => {
    linked = true;
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    const base = mockApi.handler;
    mockApi.handler = (path, options) => {
      if (options.method === "DELETE") throw new ApiError(409, "last_sign_in_method", "server words");
      return base(path, options);
    };
    await open();
    await press("Unlink Google");
    await lastAlertButtons(alert).find((b) => b.text === "Unlink Google")?.onPress?.();
    expect(await screen.findByText(/only way to sign in/)).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    alert.mockRestore();
  });

  it("asks for the password on link, then retries without opening Google again", async () => {
    let confirmed = false;
    mockConfirm.mockImplementation(async () => {
      confirmed = true;
    });
    const base = mockApi.handler;
    mockApi.handler = (path, options) => {
      if (options.method === "POST" && !confirmed) {
        calls.push({ path, method: options.method, body: options.body });
        throw new ApiError(403, "reauthentication_required", null);
      }
      return base(path, options);
    };
    await open();
    await press("Link Google");
    expect(await screen.findByText(/confirm your password to link Google/)).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Password"), "pw");
    await press("Confirm");
    expect(await screen.findByText("Google linked.")).toBeTruthy();
    expect(mockConfirm).toHaveBeenCalledWith("pw");
    expect(mockGoogle.request).toHaveBeenCalledTimes(1);
    const posts = changes();
    expect(posts).toHaveLength(2);
    expect(posts[1].body).toEqual(posts[0].body);
  });

  it("asks for the password on unlink, then retries", async () => {
    linked = true;
    let confirmed = false;
    mockConfirm.mockImplementation(async () => {
      confirmed = true;
    });
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    const base = mockApi.handler;
    mockApi.handler = (path, options) => {
      if (options.method === "DELETE" && !confirmed) {
        calls.push({ path, method: options.method, body: options.body });
        throw new ApiError(403, "reauthentication_required", null);
      }
      return base(path, options);
    };
    await open();
    await press("Unlink Google");
    await lastAlertButtons(alert).find((b) => b.text === "Unlink Google")?.onPress?.();
    expect(await screen.findByText(/confirm your password to unlink Google/)).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Password"), "pw");
    await press("Confirm");
    expect(await screen.findByText("Google unlinked.")).toBeTruthy();
    expect(changes().map((c) => c.method)).toEqual(["DELETE", "DELETE"]);
    alert.mockRestore();
  });

  it("lets the person press Link Google again after oauth_failed on the retry", async () => {
    const base = mockApi.handler;
    let attempt = 0;
    mockApi.handler = (path, options) => {
      if (options.method === "POST") {
        attempt += 1;
        if (attempt === 1) throw new ApiError(403, "reauthentication_required", null);
        if (attempt === 2) throw new ApiError(401, "oauth_failed", "server words");
      }
      return base(path, options);
    };
    await open();
    await press("Link Google");
    await fireEvent.changeText(await screen.findByLabelText("Password"), "pw");
    await press("Confirm");
    expect(await screen.findByText("Linking Google didn't work. Try again.")).toBeTruthy();
    expect(screen.queryByText(/Signing in/)).toBeNull();
    await press("Link Google");
    expect(await screen.findByText("Google linked.")).toBeTruthy();
    expect(mockGoogle.request).toHaveBeenCalledTimes(2);
  });

  it.each([
    [new ApiError(401, "oauth_failed", "server words")],
    [new GoogleSignInError()],
  ])("says linking didn't work, not signing in (%s)", async (error) => {
    mockGoogle.request.mockRejectedValue(error);
    await open();
    await press("Link Google");
    expect(await screen.findByText("Linking Google didn't work. Try again.")).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
  });

  it.each(["identity_not_found", "provider_already_linked"])(
    "reloads the state on %s",
    async (code) => {
      const base = mockApi.handler;
      mockApi.handler = (path, options) => {
        if (options.method === "POST") {
          linked = true;
          throw new ApiError(409, code, null);
        }
        return base(path, options);
      };
      await open();
      await press("Link Google");
      expect(await screen.findByRole("button", { name: "Unlink Google" })).toBeTruthy();
    },
  );

  it("shows a failed load with a retry", async () => {
    let fail = true;
    const base = mockApi.handler;
    mockApi.handler = (path, options) => {
      if (fail) throw new ApiError(503, "service_unavailable", null);
      return base(path, options);
    };
    await open();
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    fail = false;
    await press("Try again");
    expect(await screen.findByRole("button", { name: "Link Google" })).toBeTruthy();
  });
});
