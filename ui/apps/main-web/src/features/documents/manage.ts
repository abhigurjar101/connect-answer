import { apiCall } from "../../lib/api";
import { type DocumentFile, type StoredDocument } from "./api";

/** Calls to the documents routes added on 3 December 2026: search across every document,
 *  the organization's upload settings, several files in one upload, many documents as one
 *  zip, moving a document with a note, its history, and emailing its file. Typed here by
 *  hand until the contract is generated again. A refusal shows the API's own words. */

const base = (tenantId: string) => `/tenants/${tenantId}/documents`;
const post = (body: unknown) => ({ method: "POST", body });

export interface DocumentQuery {
  title?: string;
  /** Words on the pages, web-search style: "exact phrase", or, -without. */
  words?: string;
  kind?: string;
  owner_type?: string;
  owner_id?: string;
  source?: string;
  received_from?: string;
  received_to?: string;
  inactive?: boolean;
  limit?: number;
  offset?: number;
}

export interface SearchHit {
  document: StoredDocument;
  /** The pages whose words matched, when the search named words. */
  pages: number[];
}

export function searchDocuments(tenantId: string, query: DocumentQuery): Promise<{ hits: SearchHit[]; total: number }> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === "" || value === false) continue;
    params.set(key, String(value));
  }
  const text = params.toString();
  return apiCall(`${base(tenantId)}/search${text ? `?${text}` : ""}`);
}

export interface UploadSettings {
  max_mb: number;
  content_types: string[];
  max_files: number;
  notify_order_documents: boolean;
  bundle_hours: number;
  updated_at?: string | null;
}

export const fetchUploadSettings = (tenantId: string) => apiCall<UploadSettings>(`${base(tenantId)}/settings`);
export const saveUploadSettings = (tenantId: string, settings: UploadSettings) =>
  apiCall<UploadSettings>(`${base(tenantId)}/settings`, { method: "PUT", body: settings });

export interface NewFile {
  kind: string;
  title: string;
  content_type: string;
  /** The file, base64. */
  data: string;
}

/** Several files for one record. Every file is checked before any is kept. */
export const uploadDocuments = (tenantId: string, ownerType: string, ownerId: string, files: NewFile[]) =>
  apiCall<{ documents: StoredDocument[] }>(`${base(tenantId)}/batch`, post({ owner_type: ownerType, owner_id: ownerId, files })).then((found) => found.documents);

export interface Bundle {
  id: string;
  file_count: number;
  size_bytes: number;
  created_at: string;
  expires_at: string;
  /** The name the person gave the zip, without `.zip`; empty when none was given. */
  name?: string;
}

export const makeBundle = (tenantId: string, documentIds: string[], name = "") =>
  apiCall<Bundle>(`${base(tenantId)}/bundles`, post(name.trim() ? { document_ids: documentIds, name: name.trim() } : { document_ids: documentIds }));
export const downloadBundle = (tenantId: string, bundleId: string) => apiCall<DocumentFile>(`${base(tenantId)}/bundles/${bundleId}`);
/** The zips the signed-in person asked for, newest first; a lapsed one no longer downloads. */
export const fetchBundles = (tenantId: string) => apiCall<{ bundles: Bundle[] }>(`${base(tenantId)}/bundles`).then((found) => found.bundles);

export interface HistoryEntry {
  id: string;
  /** moved or emailed. */
  action: string;
  at: string;
  by: string | null;
  note: string;
  from_owner_type: string;
  from_owner_id: string | null;
  to_owner_type: string;
  to_owner_id: string | null;
  sent_to: string;
}

export const moveDocument = (tenantId: string, id: string, ownerType: string, ownerId: string, note: string) =>
  apiCall<StoredDocument>(`${base(tenantId)}/${id}/move`, post({ owner_type: ownerType, owner_id: ownerId, note }));
export const fetchDocumentHistory = (tenantId: string, id: string) =>
  apiCall<{ entries: HistoryEntry[] }>(`${base(tenantId)}/${id}/history`).then((found) => found.entries);

/** Email the file of the version in force to one address. A fax's id is its document's. */
export const emailDocument = (tenantId: string, id: string, to: string, subject: string, message: string) =>
  apiCall<HistoryEntry>(`${base(tenantId)}/${id}/email`, post({ to, subject, message }));

/** The file types an organization may take, with their names. */
export const FILE_TYPES: { type: string; label: string }[] = [
  { type: "application/pdf", label: "PDF" },
  { type: "image/png", label: "PNG" },
  { type: "image/jpeg", label: "JPEG" },
  { type: "image/tiff", label: "TIFF" },
  { type: "text/plain", label: "Text" },
];
