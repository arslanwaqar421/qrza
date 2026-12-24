import { getIdentities, linkGoogle, unlinkGoogle } from "../src/api/identities";

const mockAuthorized = jest.fn(async (_path: string, _options?: unknown) => undefined);
jest.mock("../src/auth/session", () => ({
  session: {
    authorized: (path: string, options?: unknown) => mockAuthorized(path, options),
  },
}));

beforeEach(() => jest.clearAllMocks());

describe("identities API", () => {
  it("lists linked providers", async () => {
    const signal = new AbortController().signal;
    await getIdentities(signal);
    expect(mockAuthorized).toHaveBeenCalledWith("/auth/identities", { signal });
  });

  it("links Google with the ID token and nonce in the body", async () => {
    await linkGoogle("id.token", "the-nonce");
    expect(mockAuthorized).toHaveBeenCalledWith("/auth/identities", {
      method: "POST",
      body: { provider: "google", id_token: "id.token", nonce: "the-nonce" },
    });
  });

  it("unlinks Google", async () => {
    await unlinkGoogle();
    expect(mockAuthorized).toHaveBeenCalledWith("/auth/identities/google", { method: "DELETE" });
  });
});
