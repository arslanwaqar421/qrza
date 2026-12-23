import { parseAccountLink } from "../src/links/accountLinks";
import { PendingLinks, pendingLinks } from "../src/links/pendingLinks";
import { redirectSystemPath } from "../src/app/+native-intent";

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd";

describe("parseAccountLink", () => {
  it.each([
    [`qrza://verify-email#token=${TOKEN}`, "verify-email"],
    [`qrza:///reset-password#token=${TOKEN}`, "reset-password"],
    [`qrza://group-invite/#token=${TOKEN}`, "group-invite"],
    [`https://app.example.com/verify-email#token=${TOKEN}`, "verify-email"],
    [`https://app.example.com/base/group-invite#token=${TOKEN}`, "group-invite"],
    [`https://app.example.com/invite#token=${TOKEN}`, "invite"],
    [`qrza://invite#token=${TOKEN}`, "invite"],
    [`exp://192.168.1.20:8081/--/reset-password#token=${TOKEN}`, "reset-password"],
    [`/verify-email#token=${TOKEN}`, "verify-email"],
  ])("reads %s", (raw, kind) => {
    expect(parseAccountLink(raw)).toEqual({ kind, path: `/${kind}`, token: TOKEN });
  });

  it("reads the token from the fragment only, never the query", () => {
    expect(parseAccountLink(`qrza://verify-email?token=${TOKEN}`)).toEqual({
      kind: "verify-email",
      path: "/verify-email",
      token: null,
    });
  });

  it.each([
    ["no token", "qrza://verify-email"],
    ["a short token", "qrza://verify-email#token=abc"],
    ["characters a token never has", `qrza://verify-email#token=${TOKEN}%3Cscript%3E`],
    ["two tokens", `qrza://verify-email#token=${TOKEN}&token=${TOKEN}`],
    ["bad escapes", "qrza://verify-email#token=%E0%A4%A"],
    ["an overlong token", `qrza://verify-email#token=${"a".repeat(129)}`],
  ])("opens the screen without a token for %s", (_, raw) => {
    expect(parseAccountLink(raw)?.token).toBeNull();
  });

  it.each([
    "qrza://workspaces/w1",
    "https://app.example.com/notifications",
    "qrza://workspaces/w1/verify-email#token=x",
    "qrza://verify-emails#token=x",
    "/",
    "",
    "not a link at all",
  ])("leaves %s alone", (raw) => {
    expect(parseAccountLink(raw)).toBeNull();
  });

  it("refuses absurdly long input", () => {
    expect(parseAccountLink(`qrza://verify-email#token=${"a".repeat(5000)}`)).toBeNull();
  });
});

describe("PendingLinks", () => {
  it("holds a token until it is cleared, telling listeners", () => {
    const store = new PendingLinks();
    const listener = jest.fn();
    store.subscribe(listener);
    store.hold("verify-email", TOKEN);
    expect(store.get("verify-email")).toBe(TOKEN);
    store.clear("verify-email");
    expect(store.get("verify-email")).toBeNull();
    expect(listener).toHaveBeenCalledTimes(2);
  });

  it("only clears the token it was asked to", () => {
    const store = new PendingLinks();
    store.hold("reset-password", TOKEN);
    store.clear("reset-password", "another-token-that-is-long-enough");
    expect(store.get("reset-password")).toBe(TOKEN);
  });

  it.each(["group-invite", "invite"] as const)("comes back to a %s once, after sign-in", (kind) => {
    const store = new PendingLinks();
    store.resumeInviteAfterSignIn(kind);
    expect(store.takeInviteResume()).toBeNull();
    store.hold(kind, TOKEN);
    store.resumeInviteAfterSignIn(kind);
    expect(store.takeInviteResume()).toBe(kind);
    expect(store.takeInviteResume()).toBeNull();
  });

  it("forgets the wish to come back when the invitation is cleared", () => {
    const store = new PendingLinks();
    store.hold("group-invite", TOKEN);
    store.resumeInviteAfterSignIn("group-invite");
    store.clear("group-invite");
    store.hold("group-invite", TOKEN);
    expect(store.takeInviteResume()).toBeNull();
  });

  it("keeps the wish to come back when another kind of token is cleared", () => {
    const store = new PendingLinks();
    store.hold("invite", TOKEN);
    store.hold("group-invite", TOKEN);
    store.resumeInviteAfterSignIn("invite");
    store.clear("group-invite");
    expect(store.takeInviteResume()).toBe("invite");
  });
});

describe("redirectSystemPath", () => {
  it.each([
    "com.googleusercontent.apps.123-abc:/oauthredirect?code=secret-code&state=s",
    "/oauthredirect?code=secret-code&state=s",
  ])("keeps Google's redirect (and its code) out of the routes: %s", (path) => {
    expect(redirectSystemPath({ path, initial: false })).toBe("/sign-in");
  });

  afterEach(() => {
    pendingLinks.clear("verify-email");
    pendingLinks.clear("group-invite");
  });

  it("opens the bare path and keeps the token in memory", () => {
    const path = redirectSystemPath({ path: `qrza://verify-email#token=${TOKEN}`, initial: true });
    expect(path).toBe("/verify-email");
    expect(path).not.toContain(TOKEN);
    expect(pendingLinks.get("verify-email")).toBe(TOKEN);
  });

  it("passes other links through unchanged", () => {
    expect(redirectSystemPath({ path: "qrza://workspaces/w1", initial: false })).toBe(
      "qrza://workspaces/w1",
    );
  });

  it("never passes a token on in a link it doesn't know", () => {
    const path = redirectSystemPath({
      path: `qrza://Verify-Email/x#token=${TOKEN}`,
      initial: true,
    });
    expect(path).toBe("qrza://Verify-Email/x");
  });

  it("drops a held invitation when a broken invitation link arrives", () => {
    pendingLinks.hold("group-invite", TOKEN);
    expect(redirectSystemPath({ path: "qrza://group-invite", initial: false })).toBe(
      "/group-invite",
    );
    expect(pendingLinks.get("group-invite")).toBeNull();
  });
});
