import type { ConfigContext, ExpoConfig } from "expo/config";

/**
 * The app config is app.json; this adds what depends on the build's
 * environment.
 *
 * QRZA_APP_LINK_HOST (build time, optional): the host of QRZA_APP_BASE_URL,
 * where the API's mails link to (for example app.example.com). When it is set,
 * links to https://<host>/verify-email, /reset-password and /group-invite open
 * the app (iOS universal links, Android verified App Links) instead of the
 * browser. The host must also serve /.well-known/apple-app-site-association and
 * /.well-known/assetlinks.json for this app, or the systems ignore the claim.
 * Without it, only qrza:// links open the app.
 */

export const LINK_PATHS = ["/verify-email", "/reset-password", "/group-invite"] as const;

// A plain DNS host name: no scheme, port, path or wildcard.
const HOST = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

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
  withAppLinks(config as ExpoConfig, linkHost(process.env.QRZA_APP_LINK_HOST));
