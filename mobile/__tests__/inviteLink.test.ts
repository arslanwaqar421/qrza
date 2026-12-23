const mockConstants: { expoConfig: { extra?: Record<string, unknown> } | null } = { expoConfig: null };
jest.mock("expo-constants", () => ({
  __esModule: true,
  get default() {
    return mockConstants;
  },
}));

import { invitationLink } from "../src/links/inviteLink";

const TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd";

describe("invitationLink", () => {
  it("puts the token in the fragment of an https link on the build's link host", () => {
    mockConstants.expoConfig = { extra: { appLinkHost: "app.example.com" } };
    expect(invitationLink(TOKEN)).toBe(`https://app.example.com/invite#token=${TOKEN}`);
  });

  it.each([null, {}, { appLinkHost: "" }, { appLinkHost: "evil.com/x?" }, { appLinkHost: 7 }])(
    "gives no link without a usable host (%p)",
    (extra) => {
      mockConstants.expoConfig = extra === null ? null : { extra };
      expect(invitationLink(TOKEN)).toBeNull();
    },
  );
});
