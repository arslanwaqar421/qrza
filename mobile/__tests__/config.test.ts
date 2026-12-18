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
