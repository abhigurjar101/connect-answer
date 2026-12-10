import { apiCall } from "../../lib/api";
import { guarded } from "../../lib/access";

/**
 * Setup record lists (`/tenants/{id}/reference/records`): small lists of rows with a few
 * named plain values that a setup screen keeps, such as fax shifts or report groups. Each
 * list is described by the API (its fields); a personal list (a profile, tickets sent) holds
 * each person's own rows and is reached through `mine`.
 */

export type RecordValue = string | number | boolean | string[] | null;

export interface SetupField {
  name: string;
  label: string;
  kind: string;
  required: boolean;
  max_length: number;
  choices: string[];
  minimum: number | null;
  maximum: number | null;
}

export interface SetupList {
  owner: string;
  key: string;
  label: string;
  unique: string;
  personal: boolean;
  fields: SetupField[];
}

export interface SetupRecord {
  id: string;
  active: boolean;
  values: Record<string, RecordValue>;
  created_at: string;
  created_by: string | null;
  updated_at: string;
  updated_by: string | null;
}

export interface SetupRecords {
  list: SetupList;
  records: SetupRecord[];
}

export interface RecordInput {
  values: Record<string, RecordValue>;
  active?: boolean;
}

const base = (tenantId: string, owner: string, key: string) =>
  `/tenants/${encodeURIComponent(tenantId)}/reference/records/${encodeURIComponent(owner)}/${encodeURIComponent(key)}`;

export const fetchRecords = (tenantId: string, owner: string, key: string) => apiCall<SetupRecords>(base(tenantId, owner, key));

export const addRecord = (tenantId: string, owner: string, key: string, input: RecordInput) =>
  guarded("reference.lists.change", "changing the setup lists", () =>
    apiCall<SetupRecord>(base(tenantId, owner, key), { method: "POST", body: { active: true, ...input } }),
  );

export const saveRecord = (tenantId: string, owner: string, key: string, id: string, input: RecordInput) =>
  guarded("reference.lists.change", "changing the setup lists", () =>
    apiCall<SetupRecord>(`${base(tenantId, owner, key)}/${encodeURIComponent(id)}`, { method: "PUT", body: { active: true, ...input } }),
  );

export const removeRecord = (tenantId: string, owner: string, key: string, id: string) =>
  guarded("reference.lists.change", "changing the setup lists", () =>
    apiCall<void>(`${base(tenantId, owner, key)}/${encodeURIComponent(id)}`, { method: "DELETE" }),
  );

/** Adds the row, or changes the one already there (`existing`). */
export const putRecord = (tenantId: string, owner: string, key: string, existing: SetupRecord | undefined, input: RecordInput) =>
  existing ? saveRecord(tenantId, owner, key, existing.id, input) : addRecord(tenantId, owner, key, input);

export const fetchMyRecords = (tenantId: string, owner: string, key: string) => apiCall<SetupRecords>(`${base(tenantId, owner, key)}/mine`);

export const addMyRecord = (tenantId: string, owner: string, key: string, input: RecordInput) =>
  apiCall<SetupRecord>(`${base(tenantId, owner, key)}/mine`, { method: "POST", body: { active: true, ...input } });

export const saveMyRecord = (tenantId: string, owner: string, key: string, id: string, input: RecordInput) =>
  apiCall<SetupRecord>(`${base(tenantId, owner, key)}/mine/${encodeURIComponent(id)}`, { method: "PUT", body: { active: true, ...input } });

/** A value as text for a grid cell. */
export function recordText(value: RecordValue | undefined): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

/** The first row whose `field` holds `value` (a list keyed by another record's id). */
export function recordBy(records: SetupRecord[] | undefined, field: string, value: string): SetupRecord | undefined {
  return (records ?? []).find((record) => String(record.values[field] ?? "") === value);
}
