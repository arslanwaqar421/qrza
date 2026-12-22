/**
 * Payment accounts and providers (/api/v1/payment-providers,
 * /api/v1/me/payment-accounts and a workspace member's accounts). Lists are
 * masked to the last four digits; only the reveal calls answer the full
 * number, which is never logged or kept beyond the screen showing it.
 */

import { session } from "../auth/session";
import { segment } from "./http";

export type ProviderKind = "bank" | "wallet";

export type PaymentProvider = {
  id: string;
  code: string;
  name: string;
  kind: ProviderKind;
  logo_key: string | null;
  account_number_pattern: string;
  iban_supported: boolean;
};

export type PaymentAccount = {
  id: string;
  user_id: string;
  provider: { id: string; code: string; name: string; kind: ProviderKind };
  account_type: "bank_account" | "mobile_wallet";
  account_title: string;
  masked_number: string;
  last4: string;
  has_iban: boolean;
  nickname: string | null;
  is_default: boolean;
  status: "active" | "deactivated";
  version: number;
  created_at: string;
  updated_at: string;
};

export type RevealedAccount = { id: string; account_number: string; iban: string | null };

/** A bank needs its IBAN (account number optional); a wallet its mobile number. */
export type NewPaymentAccount = {
  provider_id: string;
  account_title: string;
  account_number?: string;
  iban?: string;
  nickname?: string;
};

/** Only the fields given change; `nickname: null` clears it. */
export type PaymentAccountChanges = { account_title?: string; nickname?: string | null };

/** Limits the API checks (payment_accounts domain model). */
export const TITLE_MIN = 2;
export const TITLE_MAX = 100;
export const NICKNAME_MAX = 40;
export const NUMBER_MAX = 64;

type Items<T> = { items: T[] };

const MINE = "/me/payment-accounts";

function mine(accountId: string): string {
  return `${MINE}/${segment(accountId)}`;
}

function theirs(workspaceId: string, userId: string): string {
  return `/workspaces/${segment(workspaceId)}/users/${segment(userId)}/payment-accounts`;
}

export async function listProviders(signal?: AbortSignal): Promise<PaymentProvider[]> {
  return (await session.authorized<Items<PaymentProvider>>("/payment-providers", { signal })).items;
}

/** The signed-in person's accounts, active first. */
export async function listMyAccounts(signal?: AbortSignal): Promise<PaymentAccount[]> {
  return (await session.authorized<Items<PaymentAccount>>(MINE, { signal })).items;
}

export function addAccount(body: NewPaymentAccount): Promise<PaymentAccount> {
  return session.authorized<PaymentAccount>(MINE, { method: "POST", body });
}

/** Change title or nickname of the version last read. */
export function changeAccount(
  account: Pick<PaymentAccount, "id" | "version">,
  changes: PaymentAccountChanges,
): Promise<PaymentAccount> {
  return session.authorized<PaymentAccount>(mine(account.id), {
    method: "PATCH",
    body: changes,
    ifMatch: `"${account.version}"`,
  });
}

export function setDefaultAccount(accountId: string): Promise<PaymentAccount> {
  return session.authorized<PaymentAccount>(`${mine(accountId)}/set-default`, { method: "POST" });
}

export function deactivateAccount(accountId: string): Promise<PaymentAccount> {
  return session.authorized<PaymentAccount>(`${mine(accountId)}/deactivate`, { method: "POST" });
}

/** The full number of one's own account; needs a recent sign-in (reauthentication_required). */
export function revealMyAccount(accountId: string): Promise<RevealedAccount> {
  return session.authorized<RevealedAccount>(`${mine(accountId)}/reveal`, { method: "POST" });
}

/** The active accounts, masked, of someone the signed-in person owes in the workspace. */
export async function listAccountsOf(
  workspaceId: string,
  userId: string,
  signal?: AbortSignal,
): Promise<PaymentAccount[]> {
  return (await session.authorized<Items<PaymentAccount>>(theirs(workspaceId, userId), { signal }))
    .items;
}

/** The full number of someone's account, to copy into a banking app; audited by the API. */
export function revealAccountOf(
  workspaceId: string,
  userId: string,
  accountId: string,
): Promise<RevealedAccount> {
  return session.authorized<RevealedAccount>(
    `${theirs(workspaceId, userId)}/${segment(accountId)}/reveal`,
    { method: "POST" },
  );
}
