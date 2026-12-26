/** Shapes the QRZA API answers with. Ids are UUID strings; times are ISO 8601. */

export type TokenResponse = {
  token_type: "Bearer";
  access_token: string;
  expires_in: number;
  refresh_token: string;
  refresh_expires_at: string;
};

export type Account = {
  id: string;
  email: string | null;
  display_name: string;
  email_verified_at: string | null;
  last_active_workspace_id: string | null;
  /** The profile picture, null for none; only the full profile carries it. */
  avatar_id?: string | null;
  /**
   * Null until the person has finished the first-run welcome. Only the full
   * profile (GET /me) carries it; a sign-in answer leaves it out.
   */
  onboarding_completed_at?: string | null;
};

export type Locale = "en" | "ur";

export type SignInResponse = TokenResponse & { user: Account };

export type Profile = Account & {
  phone_e164: string | null;
  locale: Locale;
  onboarding_completed_at: string | null;
  created_at: string;
  updated_at: string;
};
