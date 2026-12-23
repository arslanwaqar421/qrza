import type { ConfigContext, ExpoConfig } from "expo/config";

/**
 * The app config is app.json; this adds what depends on the build's
 * environment.
 *
 * QRZA_APP_LINK_HOST (build time, optional): the host of QRZA_APP_BASE_URL,
 * where the API's mails link to (for example app.example.com). When it is set,
 * links to https://<host>/verify-email, /reset-password, /group-invite and /invite open
 * the app (iOS universal links, Android verified App Links) instead of the
 * browser. The host must also serve /.well-known/apple-app-site-association and
 * /.well-known/assetlinks.json for this app, or the systems ignore the claim.
 * Without it, only qrza:// links open the app. The host is also kept in
 * extra.appLinkHost, so a shared workspace invitation carries an https link
 * (https://<host>/invite#token=...) that the admin web answers too.
 *
 * QRZA_EAS_PROJECT_ID (build time, optional): the EAS project's id (a UUID,
 * from `npx eas-cli@latest init` or expo.dev), which push notifications need
 * to get an Expo push token. A projectId already in app.json's extra.eas is
 * kept when the variable is unset. Without either, the app runs without push
 * and the in-app notifications still work.
 *
 * QRZA_GOOGLE_SERVICES_FILE (build time, optional): the path to the Firebase
 * project's google-services.json for this app (package name from the Firebase
 * console), which push on Android needs (Firebase Cloud Messaging; the FCM
 * credentials go to the EAS project too). On EAS, a file environment variable
 * gives this path. Without it, Android builds run without push (the in-app
 * notifications still work) and iOS is unaffected.
 */

export const LINK_PATHS = ["/verify-email", "/reset-password", "/group-invite", "/invite"] as const;

// A plain DNS host name: no scheme, port, path or wildcard.
const HOST = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The validated EAS project id, or null when none is configured. */
export function easProjectId(raw: string | undefined): string | null {
  const value = (raw ?? "").trim().toLowerCase();
  if (!value) return null;
  if (!UUID.test(value)) throw new Error("QRZA_EAS_PROJECT_ID must be the EAS project's UUID");
  return value;
}

/** The config with the EAS project id set, or unchanged without one. */
export function withEasProject(config: ExpoConfig, projectId: string | null): ExpoConfig {
  if (!projectId) return config;
  const extra = config.extra ?? {};
  const eas = (extra.eas ?? {}) as Record<string, unknown>;
  return { ...config, extra: { ...extra, eas: { ...eas, projectId } } };
}

/** The validated google-services.json path, or null when none is configured. */
export function googleServicesFile(raw: string | undefined): string | null {
  const value = (raw ?? "").trim();
  if (!value) return null;
  // Prebuild copies the file and fails the build if it is missing.
  if (!value.endsWith(".json") || /[\r\n]/.test(value)) {
    throw new Error("QRZA_GOOGLE_SERVICES_FILE must be the path to google-services.json");
  }
  return value;
}

/** The config with FCM for Android push, or unchanged without a file. */
export function withGoogleServices(config: ExpoConfig, file: string | null): ExpoConfig {
  if (!file) return config;
  return {
    ...config,
    android: { ...config.android, googleServicesFile: file },
    // Tells the app at run time that Android push can work in this build.
    extra: { ...config.extra, androidPush: true },
  };
}

/** The validated link host, or null when none is configured. */
export function linkHost(raw: string | undefined): string | null {
  const value = (raw ?? "").trim().toLowerCase();
  if (!value) return null;
  if (!HOST.test(value)) {
    throw new Error("QRZA_APP_LINK_HOST must be a host name such as app.example.com");
  }
  return value;
}

/** The config with app links for `host` added, or unchanged without a host. */
export function withAppLinks(config: ExpoConfig, host: string | null): ExpoConfig {
  if (!host) return config;
  return {
    ...config,
    extra: { ...config.extra, appLinkHost: host },
    ios: { ...config.ios, associatedDomains: [`applinks:${host}`] },
    android: {
      ...config.android,
      intentFilters: [
        {
          action: "VIEW",
          autoVerify: true,
          data: LINK_PATHS.map((path) => ({ scheme: "https", host, path })),
          category: ["BROWSABLE", "DEFAULT"],
        },
      ],
    },
  };
}

export default ({ config }: ConfigContext): ExpoConfig =>
  withGoogleServices(
    withEasProject(
      withAppLinks(config as ExpoConfig, linkHost(process.env.QRZA_APP_LINK_HOST)),
      easProjectId(process.env.QRZA_EAS_PROJECT_ID),
    ),
    googleServicesFile(process.env.QRZA_GOOGLE_SERVICES_FILE),
  );
