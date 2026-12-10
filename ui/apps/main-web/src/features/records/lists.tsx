import {
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet,
  type ReferenceList,
} from "@connect/api-contracts";

import { useWorkspace } from "../../app/WorkspaceContext";
import { useLoad } from "./hooks";
import { SelectBox, TextBox, type Option } from "./kit";

/**
 * The lists of values the screens offer (gender, link kind, document type...), read from
 * the `reference` module. Each module owns its lists; a picker finds a list by its key.
 * Reading them needs only membership of the organization.
 */

export type Lists = ReferenceList[];

export const fetchReferenceLists = (tenantId: string, owner?: string): Promise<Lists> =>
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId, owner ? { owner } : undefined).then((found) => found.lists);

/** Every list, loaded once for the page. A page still works when they do not load: its
 *  pickers become plain text boxes. */
export function useLists() {
  const { tenant } = useWorkspace();
  const loaded = useLoad(() => fetchReferenceLists(tenant.id), [tenant.id]);
  return loaded.data ?? [];
}

export function listOf(lists: Lists, key: string, owner?: string): ReferenceList | undefined {
  return lists.find((list) => list.key === key && (!owner || list.owner === owner)) ?? lists.find((list) => list.key === key);
}

/** The values offered for new entries. */
export function optionsOf(lists: Lists, key: string, owner?: string): Option[] {
  return (listOf(lists, key, owner)?.options ?? [])
    .filter((option) => option.active !== false)
    .map((option) => ({ value: option.code, label: option.label }));
}

/** The name of a saved code, even one no longer offered; the code itself if unknown. */
export function labelOf(lists: Lists, key: string, code: string | null | undefined, owner?: string): string {
  if (!code) return "";
  return listOf(lists, key, owner)?.options.find((option) => option.code === code)?.label ?? code;
}

/** A select fed by a reference list, or a text box when the list is not there. */
export function ListPick({
  lists,
  list,
  owner,
  label,
  value,
  onChange,
  required,
  hint,
}: {
  lists: Lists;
  list: string;
  owner?: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  hint?: string;
}) {
  const found = listOf(lists, list, owner);
  if (!found) return <TextBox label={label} value={value} onChange={onChange} required={required} hint={hint} />;
  return <SelectBox label={label} value={value} onChange={onChange} options={optionsOf(lists, list, owner)} required={required} hint={hint} />;
}
