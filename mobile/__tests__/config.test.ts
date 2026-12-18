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
});
