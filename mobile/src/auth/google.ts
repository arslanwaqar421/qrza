/**
 * Sign in with Google (API spec 2.x, `POST /auth/oauth/google`).
 *
 * The API issues a single-use nonce first. The phone then runs Google's OAuth
 * code flow with PKCE in the system browser (expo-auth-session), with that
 * nonce in the request, so the ID token Google returns carries it; the API
 * accepts the token only with its nonce, once. The code is exchanged for the
 * ID token here (native OAuth clients have no secret) and only the ID token
 * and nonce go to the API. Google's state is checked by expo-auth-session.
 *
 * The client ids come from the build's config (`extra.googleClientIds`, set
 * by app.config.ts from QRZA_GOOGLE_IOS_CLIENT_ID and
 * QRZA_GOOGLE_ANDROID_CLIENT_ID). Without one for this platform, Google
 * sign-in is not offered.
 */

import * as AuthSession from "expo-auth-session";
import Constants from "expo-constants";
import { Platform } from "react-native";

import { session } from "./session";

const GOOGLE_CLIENT_ID = /^([0-9]+-[a-z0-9]+)\.apps\.googleusercontent\.com$/;

export const GOOGLE_DISCOVERY = {
  authorizationEndpoint: "https://accounts.google.com/o/oauth2/v2/auth",
  tokenEndpoint: "https://oauth2.googleapis.com/token",
};

/** Google's answer could not be used (an error page, a failed code exchange). */
export class GoogleSignInError extends Error {
  constructor() {
    super("Google sign-in failed");
    this.name = "GoogleSignInError";
  }
}

/** This platform's Google OAuth client id from the build's config, or null. */
export function googleClientId(): string | null {
  const extra = Constants.expoConfig?.extra as
    { googleClientIds?: Partial<Record<string, unknown>> } | undefined;
  const raw =
    Platform.OS === "ios" || Platform.OS === "android"
      ? extra?.googleClientIds?.[Platform.OS]
      : undefined;
  return typeof raw === "string" && GOOGLE_CLIENT_ID.test(raw) ? raw : null;
}

/** A native client's redirect: its client id reversed, as a URL scheme. */
export function googleRedirectUri(clientId: string): string {
  const prefix = GOOGLE_CLIENT_ID.exec(clientId)?.[1];
  if (!prefix) throw new GoogleSignInError();
  return `com.googleusercontent.apps.${prefix}:/oauthredirect`;
}

/** What Google's page gave: an ID token that carries `nonce`. Kept in memory only. */
export type GoogleCredential = { idToken: string; nonce: string };

/**
 * Get the API's nonce, open Google and exchange the code for an ID token.
 * Resolves "cancelled" when the person closed Google's page; throws ApiError
 * (the nonce request) and GoogleSignInError when Google's answer could not be
 * used. Sign-in and linking both start here.
 */
export async function requestGoogleCredential(): Promise<GoogleCredential | "cancelled"> {
  const clientId = googleClientId();
  if (!clientId) throw new GoogleSignInError();
  const redirectUri = googleRedirectUri(clientId);
  const nonce = await session.oauthNonce();
  const request = new AuthSession.AuthRequest({
    clientId,
    redirectUri,
    scopes: ["openid", "email", "profile"],
    responseType: AuthSession.ResponseType.Code,
    usePKCE: true,
    extraParams: { nonce },
  });
  const result = await request.promptAsync(GOOGLE_DISCOVERY);
  if (result.type === "cancel" || result.type === "dismiss") return "cancelled";
  const code = result.type === "success" ? result.params.code : undefined;
  if (!code || !request.codeVerifier) throw new GoogleSignInError();
  let idToken: string | undefined;
  try {
    const tokens = await AuthSession.exchangeCodeAsync(
      {
        clientId,
        redirectUri,
        code,
        extraParams: { code_verifier: request.codeVerifier },
      },
      GOOGLE_DISCOVERY,
    );
    idToken = tokens.idToken;
  } catch {
    throw new GoogleSignInError();
  }
  if (!idToken) throw new GoogleSignInError();
  return { idToken, nonce };
}

/**
 * Sign in with Google. Resolves "cancelled" when the person closed Google's
 * page; throws ApiError for the API's refusals and GoogleSignInError when
 * Google's answer could not be used.
 */
export async function signInWithGoogle(): Promise<"signedIn" | "cancelled"> {
  const credential = await requestGoogleCredential();
  if (credential === "cancelled") return "cancelled";
  await session.signInWithGoogle(credential.idToken, credential.nonce);
  return "signedIn";
}
