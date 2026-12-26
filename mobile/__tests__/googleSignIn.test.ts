import * as AuthSession from "expo-auth-session";

import {
  GOOGLE_DISCOVERY,
  GoogleSignInError,
  googleClientId,
  googleRedirectUri,
  requestGoogleCredential,
  signInWithGoogle,
} from "../src/auth/google";
import { ApiError } from "../src/api/errors";
import { session } from "../src/auth/session";

const CLIENT = "123-abc.apps.googleusercontent.com";
const REDIRECT = "com.googleusercontent.apps.123-abc:/oauthredirect";
const NONCE = "n".repeat(43);

let mockExtra: Record<string, unknown> = {};
jest.mock("expo-constants", () => ({
  __esModule: true,
  default: {
    get expoConfig() {
      return { extra: mockExtra };
    },
  },
}));

const mockPrompt = jest.fn();
const mockRequests: Record<string, unknown>[] = [];
jest.mock("expo-auth-session", () => ({
  ResponseType: { Code: "code" },
  AuthRequest: jest.fn().mockImplementation((config: Record<string, unknown>) => {
    mockRequests.push(config);
    return { codeVerifier: "verifier", promptAsync: mockPrompt };
  }),
  exchangeCodeAsync: jest.fn(),
}));

jest.mock("../src/auth/session", () => ({
  session: { oauthNonce: jest.fn(), signInWithGoogle: jest.fn(async () => {}) },
}));

const exchange = AuthSession.exchangeCodeAsync as jest.Mock;
const mockSession = session as unknown as {
  oauthNonce: jest.Mock;
  signInWithGoogle: jest.Mock;
};

beforeEach(() => {
  jest.clearAllMocks();
  mockRequests.length = 0;
  mockExtra = { googleClientIds: { ios: CLIENT, android: CLIENT } };
  mockSession.oauthNonce.mockResolvedValue(NONCE);
});

describe("Google sign-in", () => {
  it("reads this platform's client id from the build's config", () => {
    expect(googleClientId()).toBe(CLIENT);
    mockExtra = { googleClientIds: { ios: "not-a-client-id" } };
    expect(googleClientId()).toBeNull();
    mockExtra = {};
    expect(googleClientId()).toBeNull();
    expect(googleRedirectUri(CLIENT)).toBe(REDIRECT);
  });

  it("runs the code flow with PKCE and the API's nonce, then sends only the ID token", async () => {
    mockPrompt.mockResolvedValue({
      type: "success",
      params: { code: "the-code" },
    });
    exchange.mockResolvedValue({
      idToken: "id.token.jwt",
      accessToken: "google-access",
    });

    await expect(signInWithGoogle()).resolves.toBe("signedIn");

    expect(mockRequests).toEqual([
      {
        clientId: CLIENT,
        redirectUri: REDIRECT,
        scopes: ["openid", "email", "profile"],
        responseType: "code",
        usePKCE: true,
        extraParams: { nonce: NONCE },
      },
    ]);
    expect(mockPrompt).toHaveBeenCalledWith(GOOGLE_DISCOVERY);
    expect(exchange).toHaveBeenCalledWith(
      {
        clientId: CLIENT,
        redirectUri: REDIRECT,
        code: "the-code",
        extraParams: { code_verifier: "verifier" },
      },
      GOOGLE_DISCOVERY,
    );
    expect(mockSession.signInWithGoogle).toHaveBeenCalledWith("id.token.jwt", NONCE);
  });

  it.each(["cancel", "dismiss"])(
    "resolves cancelled when Google's page is closed (%s)",
    async (type) => {
      mockPrompt.mockResolvedValue({ type });
      await expect(signInWithGoogle()).resolves.toBe("cancelled");
      expect(exchange).not.toHaveBeenCalled();
      expect(mockSession.signInWithGoogle).not.toHaveBeenCalled();
    },
  );

  it.each([
    ["an error answer", { type: "error", params: { error: "access_denied" } }, undefined],
    ["a failed exchange", { type: "success", params: { code: "c" } }, new Error("network")],
    ["no ID token", { type: "success", params: { code: "c" } }, { accessToken: "a" }],
  ])("fails with %s and sends nothing to the API", async (_name, prompt, exchanged) => {
    mockPrompt.mockResolvedValue(prompt);
    if (exchanged instanceof Error) exchange.mockRejectedValue(exchanged);
    else exchange.mockResolvedValue(exchanged);
    await expect(signInWithGoogle()).rejects.toBeInstanceOf(GoogleSignInError);
    expect(mockSession.signInWithGoogle).not.toHaveBeenCalled();
  });

  it("passes on the 409 of a deactivated account, with its reactivation ticket", async () => {
    mockPrompt.mockResolvedValue({ type: "success", params: { code: "c" } });
    exchange.mockResolvedValue({ idToken: "id.token.jwt" });
    mockSession.signInWithGoogle.mockRejectedValueOnce(
      new ApiError(409, "account_deactivated", null, [], null, "ticket-123"),
    );
    const error = await signInWithGoogle().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("account_deactivated");
    expect((error as ApiError).reactivationTicket).toBe("ticket-123");
  });

  it("is not started without a client id", async () => {
    mockExtra = {};
    await expect(signInWithGoogle()).rejects.toBeInstanceOf(GoogleSignInError);
    expect(mockSession.oauthNonce).not.toHaveBeenCalled();
  });

  describe("requestGoogleCredential", () => {
    it("returns the ID token and nonce and sends nothing to the API", async () => {
      mockPrompt.mockResolvedValue({ type: "success", params: { code: "c" } });
      exchange.mockResolvedValue({ idToken: "id.token.jwt" });
      await expect(requestGoogleCredential()).resolves.toEqual({
        idToken: "id.token.jwt",
        nonce: NONCE,
      });
      expect(mockSession.signInWithGoogle).not.toHaveBeenCalled();
    });

    it("resolves cancelled when Google's page is closed", async () => {
      mockPrompt.mockResolvedValue({ type: "dismiss" });
      await expect(requestGoogleCredential()).resolves.toBe("cancelled");
    });

    it("fails without a client id", async () => {
      mockExtra = {};
      await expect(requestGoogleCredential()).rejects.toBeInstanceOf(GoogleSignInError);
    });
  });
});
