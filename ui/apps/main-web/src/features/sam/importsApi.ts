import { apiCall } from "../../lib/api";

/** Calls to Sam's living-list routes: imports, organizations and do-not-contact domains
 *  (`/api/v1/tenants/{id}/sales-agent/imports`, `/orgs`, `/domains/do-not-contact`). */

export type DiffKind = "new" | "changed" | "now_eligible" | "conflict" | "stopped" | "missing" | "unchanged";

export interface DiffChange {
  field: string;
  label: string;
  before: string;
  after: string;
}

export interface DiffItem {
  key: string;
  kind: DiffKind;
  email: string;
  name: string;
  org: string;
  reason: string;
  can_apply: boolean;
  lead_id: string | null;
  row: number;
  changes: DiffChange[];
  /** Why this person may have moved to another organization, or "". */
  moved: string;
  applied: boolean;
}

export interface DiffGroup {
  kind: DiffKind;
  name: string;
  count: number;
  can_apply: boolean;
}

export interface ImportBatch {
  id: string;
  origin: "leads" | "campaigns" | "imports";
  origin_name: string;
  filename: string;
  state: "preview" | "applied";
  created_at: string;
  applied_at: string | null;
  source_name: string;
  profile_used: boolean;
  campaign_id: string | null;
  counts: Record<string, number>;
  headers: string[];
  mapping: string[];
  structure_note: string;
  groups: DiffGroup[];
  items: DiffItem[];
}

export interface ImportFile {
  filename: string;
  content: string;
  source_name: string;
  mapping?: string[] | null;
  campaign_id?: string | null;
}

export interface Org {
  id: string;
  name: string;
  domain: string;
  do_not_contact: boolean;
  people: number;
}

const base = (tenantId: string) => `/tenants/${tenantId}/sales-agent`;

export const fetchImports = (tenantId: string) =>
  apiCall<{ items: ImportBatch[]; fields: string[] }>(`${base(tenantId)}/imports?limit=50`);

export const fetchImport = (tenantId: string, batchId: string) =>
  apiCall<ImportBatch>(`${base(tenantId)}/imports/${batchId}`);

export const previewImport = (tenantId: string, body: ImportFile) =>
  apiCall<ImportBatch>(`${base(tenantId)}/imports/preview`, { method: "POST", body });

export const applyImport = (tenantId: string, batchId: string, groups: string[], keys: string[]) =>
  apiCall<ImportBatch>(`${base(tenantId)}/imports/${batchId}/apply`, {
    method: "POST",
    body: { groups, keys },
  });

export const fetchOrgs = (tenantId: string, query = "") =>
  apiCall<{ items: Org[]; total: number }>(
    `${base(tenantId)}/orgs?limit=50${query ? `&q=${encodeURIComponent(query)}` : ""}`,
  );

export const setOrgDoNotContact = (tenantId: string, orgId: string, stop: boolean) =>
  apiCall<Org>(`${base(tenantId)}/orgs/${orgId}/do-not-contact`, { method: "PUT", body: { stop } });

export const fetchBlockedDomains = (tenantId: string) =>
  apiCall<{ domains: string[] }>(`${base(tenantId)}/domains/do-not-contact`).then((found) => found.domains);

export const setDomainDoNotContact = (tenantId: string, domain: string, stop: boolean) =>
  apiCall<{ domains: string[] }>(`${base(tenantId)}/domains/do-not-contact`, {
    method: "PUT",
    body: { domain, stop },
  }).then((found) => found.domains);
