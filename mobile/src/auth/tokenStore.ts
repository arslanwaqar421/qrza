/**
 * Where the refresh token lives between launches: the platform keystore via
 * expo-secure-store (iOS Keychain, Android Keystore), never AsyncStorage.
 * Entries stay on this device and are not restored from a backup. The access
 * token is never written to disk; it lives in memory only.
 */

import * as SecureStore from "expo-secure-store";

const REFRESH_KEY = "qrza.refresh_token";

const OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};

export type TokenStore = {
  readRefreshToken(): Promise<string | null>;
  writeRefreshToken(token: string): Promise<void>;
  clear(): Promise<void>;
};

export const secureTokenStore: TokenStore = {
  readRefreshToken: () => SecureStore.getItemAsync(REFRESH_KEY, OPTIONS),
  writeRefreshToken: (token) => SecureStore.setItemAsync(REFRESH_KEY, token, OPTIONS),
  clear: () => SecureStore.deleteItemAsync(REFRESH_KEY, OPTIONS),
};
