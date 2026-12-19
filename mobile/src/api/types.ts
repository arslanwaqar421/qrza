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
};

export type SignInResponse = TokenResponse & { user: Account };

export type Profile = Account & {
  phone_e164: string | null;
  locale: string;
  onboarding_completed_at: string | null;
  created_at: string;
  updated_at: string;
};
