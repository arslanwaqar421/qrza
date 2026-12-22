import {
  type SettlementPolicy,
  WORKSPACE_DESCRIPTION_MAX,
  WORKSPACE_NAME_MAX,
  type DetailChanges,
  type SettingChanges,
  type Workspace,
} from "../api/workspaces";
import { descriptionError, nameError } from "./textRules";

export function workspaceNameError(value: string): string | undefined {
  return nameError(value, WORKSPACE_NAME_MAX);
}

export function workspaceDescriptionError(value: string): string | undefined {
  return descriptionError(value, WORKSPACE_DESCRIPTION_MAX);
}

export const POLICY_OPTIONS = [
  { value: "automatic", label: "Settle at once" },
  { value: "recipient_confirmation", label: "Recipient confirms" },
] as const;

/**
 * Only the fields that differ from what the API sent, split by the endpoint
 * that changes them: details (PATCH {ws}) and settings (PATCH {ws}/settings).
 */
export function changesFrom(
  workspace: Workspace,
  form: { name: string; description: string; currency: string; policy: SettlementPolicy },
): { details: DetailChanges; settings: SettingChanges } {
  const details: DetailChanges = {};
  const settings: SettingChanges = {};
  const name = form.name.trim();
  const description = form.description.trim();
  if (name !== workspace.name) details.name = name;
  if (description !== (workspace.description ?? "")) details.description = description || null;
  // A locked currency can't change; the form may still hold an older pick.
  if (!workspace.currency_locked && form.currency !== workspace.base_currency) {
    settings.base_currency = form.currency;
  }
  if (form.policy !== workspace.settlement_policy) settings.settlement_policy = form.policy;
  return { details, settings };
}
