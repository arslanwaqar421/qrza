import { linkHost, withAppLinks } from "../app.config";
import { resolveApiUrl } from "../src/config";

describe("resolveApiUrl", () => {
  it("allows http while developing and trims a trailing slash", () => {
    expect(resolveApiUrl("http://192.168.1.20:8000/", true)).toBe("http://192.168.1.20:8000");
  });

  it("requires https in release builds", () => {
    expect(() => resolveApiUrl("http://api.example.com", false)).toThrow(/https/);
    expect(resolveApiUrl("https://api.example.com", false)).toBe("https://api.example.com");
  });

  it("refuses other schemes and junk", () => {
    expect(() => resolveApiUrl("javascript:alert(1)", true)).toThrow();
    expect(() => resolveApiUrl("not a url", true)).toThrow();
  });

  it("refuses credentials, a query or a fragment", () => {
    expect(() => resolveApiUrl("https://user:pw@api.example.com", false)).toThrow();
    expect(() => resolveApiUrl("https://api.example.com/?x=1", false)).toThrow();
    expect(() => resolveApiUrl("https://api.example.com/#x", false)).toThrow();
  });

  it("keeps a path prefix without its trailing slash", () => {
    expect(resolveApiUrl(" https://example.com/qrza/ ", false)).toBe("https://example.com/qrza");
  });
});

describe("app links", () => {
  const base = { name: "QRZA", slug: "qrza" };

  it("adds nothing without a host", () => {
    expect(linkHost(undefined)).toBeNull();
    expect(linkHost("  ")).toBeNull();
    expect(withAppLinks(base, null)).toEqual(base);
  });

  it("claims the three mail paths on the host", () => {
    const config = withAppLinks(base, linkHost("App.Example.com"));
    expect(config.ios?.associatedDomains).toEqual(["applinks:app.example.com"]);
    const filter = config.android?.intentFilters?.[0];
    expect(filter?.autoVerify).toBe(true);
    expect(filter?.data).toEqual([
      { scheme: "https", host: "app.example.com", path: "/verify-email" },
      { scheme: "https", host: "app.example.com", path: "/reset-password" },
      { scheme: "https", host: "app.example.com", path: "/group-invite" },
    ]);
  });

  it.each(["https://app.example.com", "app.example.com/x", "*.example.com", "localhost", "a b.com"])(
    "refuses %s",
    (value) => {
      expect(() => linkHost(value)).toThrow("QRZA_APP_LINK_HOST");
    },
  );
});
