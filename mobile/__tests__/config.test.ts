import {
  easProjectId,
  googleServicesFile,
  linkHost,
  withAppLinks,
  withEasProject,
  withGoogleServices,
  googleClientId,
  withGoogleSignIn,
} from "../app.config";
import { resolveApiUrl } from "../src/config";

describe("resolveApiUrl", () => {
  it("allows http while developing and trims a trailing slash", () => {
    expect(resolveApiUrl("http://192.168.1.20:8000/", true)).toBe(
      "http://192.168.1.20:8000",
    );
  });

  it("requires https in release builds", () => {
    expect(() => resolveApiUrl("http://api.example.com", false)).toThrow(
      /https/,
    );
    expect(resolveApiUrl("https://api.example.com", false)).toBe(
      "https://api.example.com",
    );
  });

  it("refuses other schemes and junk", () => {
    expect(() => resolveApiUrl("javascript:alert(1)", true)).toThrow();
    expect(() => resolveApiUrl("not a url", true)).toThrow();
  });

  it("refuses credentials, a query or a fragment", () => {
    expect(() =>
      resolveApiUrl("https://user:pw@api.example.com", false),
    ).toThrow();
    expect(() =>
      resolveApiUrl("https://api.example.com/?x=1", false),
    ).toThrow();
    expect(() => resolveApiUrl("https://api.example.com/#x", false)).toThrow();
  });

  it("keeps a path prefix without its trailing slash", () => {
    expect(resolveApiUrl(" https://example.com/qrza/ ", false)).toBe(
      "https://example.com/qrza",
    );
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

  it.each([
    "https://app.example.com",
    "app.example.com/x",
    "*.example.com",
    "localhost",
    "a b.com",
  ])("refuses %s", (value) => {
    expect(() => linkHost(value)).toThrow("QRZA_APP_LINK_HOST");
  });
});

describe("EAS project id", () => {
  const base = { name: "QRZA", slug: "qrza", extra: { other: 1 } };

  it("leaves the config alone without one", () => {
    expect(easProjectId(undefined)).toBeNull();
    expect(easProjectId(" ")).toBeNull();
    expect(withEasProject(base, null)).toEqual(base);
  });

  it("sets extra.eas.projectId and keeps the rest", () => {
    const id = easProjectId(" 3F2504E0-4F89-41D3-9A0C-0305E82C3301 ");
    expect(id).toBe("3f2504e0-4f89-41d3-9a0c-0305e82c3301");
    expect(withEasProject(base, id).extra).toEqual({
      other: 1,
      eas: { projectId: "3f2504e0-4f89-41d3-9a0c-0305e82c3301" },
    });
  });

  it.each(["not-a-uuid", "3f2504e0-4f89-41d3-9a0c", "../x"])(
    "refuses %p",
    (value) => {
      expect(() => easProjectId(value)).toThrow("QRZA_EAS_PROJECT_ID");
    },
  );
});

describe("google-services.json for Android push", () => {
  const base = {
    name: "QRZA",
    slug: "qrza",
    android: { package: "x" },
    extra: { other: 1 },
  };

  it("leaves the config alone without one, so Android has no push", () => {
    expect(googleServicesFile(undefined)).toBeNull();
    expect(googleServicesFile("  ")).toBeNull();
    expect(withGoogleServices(base, null)).toEqual(base);
  });

  it("sets android.googleServicesFile and marks Android push as built", () => {
    const file = googleServicesFile(" /tmp/eas/google-services.json ");
    const config = withGoogleServices(base, file);
    expect(config.android).toEqual({
      package: "x",
      googleServicesFile: "/tmp/eas/google-services.json",
    });
    expect(config.extra).toEqual({ other: 1, androidPush: true });
  });

  it.each(["/tmp/google-services.txt", "google-services.json\nx"])(
    "refuses %p",
    (value) => {
      expect(() => googleServicesFile(value)).toThrow(
        "QRZA_GOOGLE_SERVICES_FILE",
      );
    },
  );
});

describe("Google sign-in clients", () => {
  const IOS = "123-ios.apps.googleusercontent.com";
  const ANDROID = "123-android.apps.googleusercontent.com";
  const base = { name: "QRZA", slug: "qrza", scheme: "qrza", extra: { a: 1 } };

  it("is left out without client ids", () => {
    expect(googleClientId(undefined, "X")).toBeNull();
    expect(googleClientId(" ", "X")).toBeNull();
    expect(withGoogleSignIn(base, { ios: null, android: null })).toEqual(base);
  });

  it("adds each client's reversed id as a scheme and the ids to extra", () => {
    const config = withGoogleSignIn(base, {
      ios: googleClientId(` ${IOS} `, "X"),
      android: googleClientId(ANDROID, "X"),
    });
    expect(config.scheme).toEqual([
      "qrza",
      "com.googleusercontent.apps.123-ios",
      "com.googleusercontent.apps.123-android",
    ]);
    expect(config.extra).toEqual({
      a: 1,
      googleClientIds: { ios: IOS, android: ANDROID },
    });
  });

  it.each([
    "abc",
    "123-x.apps.example.com",
    "https://123-x.apps.googleusercontent.com",
  ])("refuses %s", (value) => {
    expect(() => googleClientId(value, "QRZA_GOOGLE_IOS_CLIENT_ID")).toThrow(
      "QRZA_GOOGLE_IOS_CLIENT_ID",
    );
  });
});
