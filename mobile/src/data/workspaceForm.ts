import {
  type SettlementPolicy,
  WORKSPACE_DESCRIPTION_MAX,
  WORKSPACE_NAME_MAX,
  type Workspace,
  type WorkspaceChanges,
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

/** Only the fields that differ from what the API sent. */
export function changesFrom(
  workspace: Workspace,
  form: { name: string; description: string; currency: string; policy: SettlementPolicy },
): WorkspaceChanges {
  const changes: WorkspaceChanges = {};
  const name = form.name.trim();
  const description = form.description.trim();
  if (name !== workspace.name) changes.name = name;
  if (description !== (workspace.description ?? "")) changes.description = description || null;
  if (form.currency !== workspace.base_currency) changes.base_currency = form.currency;
  if (form.policy !== workspace.settlement_policy) changes.settlement_policy = form.policy;
  return changes;
}
