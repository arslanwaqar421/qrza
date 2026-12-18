import {
  type SettlementPolicy,
  WORKSPACE_DESCRIPTION_MAX,
  WORKSPACE_NAME_MAX,
  type Workspace,
  type WorkspaceChanges,
} from "../api/workspaces";

const CONTROL = /\p{C}/u;

export function workspaceNameError(value: string): string | undefined {
  const name = value.trim();
  if (!name) return "Enter a name.";
  if ([...name].length > WORKSPACE_NAME_MAX) return `Use at most ${WORKSPACE_NAME_MAX} characters.`;
  if (CONTROL.test(name)) return "Remove hidden or control characters.";
  return undefined;
}

export function workspaceDescriptionError(value: string): string | undefined {
  const text = value.trim();
  if ([...text].length > WORKSPACE_DESCRIPTION_MAX) {
    return `Use at most ${WORKSPACE_DESCRIPTION_MAX} characters.`;
  }
  // Line breaks are control characters too, and the API refuses them.
  if (CONTROL.test(text)) return "Use one line, without hidden characters.";
  return undefined;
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
