import {
  addDocumentLinkApiV1TenantsTenantIdDocumentsDocumentIdLinksPost,
  changeDocumentApiV1TenantsTenantIdDocumentsDocumentIdPut,
  deactivateDocumentApiV1TenantsTenantIdDocumentsDocumentIdDeactivatePost,
  downloadDocumentApiV1TenantsTenantIdDocumentsDocumentIdDownloadGet,
  getDocumentApiV1TenantsTenantIdDocumentsDocumentIdGet,
  listDocumentLinksApiV1TenantsTenantIdDocumentsDocumentIdLinksGet,
  listDocumentsApiV1TenantsTenantIdDocumentsGet,
  listDocumentVersionsApiV1TenantsTenantIdDocumentsDocumentIdVersionsGet,
  reactivateDocumentApiV1TenantsTenantIdDocumentsDocumentIdReactivatePost,
  removeDocumentLinkApiV1TenantsTenantIdDocumentsDocumentIdLinksLinkIdDelete,
  uploadDocumentApiV1TenantsTenantIdDocumentsPost,
  type DocumentFileResponse,
  type DocumentLinkModel,
  type DocumentVersionModel,
  type StoredDocumentModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The documents screens' calls to the `documents` module's routes. A document belongs to
 *  one record (its owner) and may be linked to more; it is never deleted. */

export type StoredDocument = StoredDocumentModel;
export type DocumentVersion = DocumentVersionModel;
export type DocumentLink = DocumentLinkModel;
export type DocumentFile = DocumentFileResponse;

export interface DocumentSearch {
  owner_type: string;
  owner_id: string;
  inactive?: boolean;
  limit?: number;
  offset?: number;
}

const see = <T>(what: string, call: () => Promise<T>) => guarded("documents.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("documents.change", what, call);

/** The documents a record owns or is linked to, newest first. */
export const fetchDocuments = (tenantId: string, search: DocumentSearch): Promise<Page<StoredDocument>> =>
  see("the documents", () =>
    listDocumentsApiV1TenantsTenantIdDocumentsGet(tenantId, {
      owner_type: search.owner_type,
      owner_id: search.owner_id,
      ...only({ inactive: search.inactive, limit: search.limit, offset: search.offset }),
    }),
  ).then((found) => ({ rows: found.documents, total: found.total }));

export const fetchDocument = (tenantId: string, id: string) => see("this document", () => getDocumentApiV1TenantsTenantIdDocumentsDocumentIdGet(tenantId, id));

export interface Upload {
  owner_type: string;
  owner_id: string;
  kind: string;
  title: string;
  content_type: string;
  /** The file, base64. */
  data: string;
}

export const uploadDocument = (tenantId: string, upload: Upload) =>
  change("uploading documents", () => uploadDocumentApiV1TenantsTenantIdDocumentsPost(tenantId, upload));

export const saveDocument = (tenantId: string, id: string, kind: string, title: string, note?: string) =>
  change("changing documents", () => changeDocumentApiV1TenantsTenantIdDocumentsDocumentIdPut(tenantId, id, note === undefined ? { kind, title } : { kind, title, note }));

export const setDocumentActive = (tenantId: string, id: string, active: boolean) =>
  change(active ? "reactivating documents" : "deactivating documents", () =>
    active
      ? reactivateDocumentApiV1TenantsTenantIdDocumentsDocumentIdReactivatePost(tenantId, id)
      : deactivateDocumentApiV1TenantsTenantIdDocumentsDocumentIdDeactivatePost(tenantId, id),
  );

/** The file of the version in force, or of `version`. */
export const downloadDocument = (tenantId: string, id: string, version?: number) =>
  see("downloading documents", () => downloadDocumentApiV1TenantsTenantIdDocumentsDocumentIdDownloadGet(tenantId, id, version ? { version } : undefined));

/** The file of a restricted version: one from before a redaction, which still shows what
 *  the redaction painted over. Needs `documents.originals.see` besides `documents.see`. */
export const downloadOriginal = (tenantId: string, id: string, version: number) =>
  guarded("documents.originals.see", "a version from before a redaction", () =>
    downloadDocumentApiV1TenantsTenantIdDocumentsDocumentIdDownloadGet(tenantId, id, { version }),
  );

export const fetchVersions = (tenantId: string, id: string) =>
  see("the document's versions", () => listDocumentVersionsApiV1TenantsTenantIdDocumentsDocumentIdVersionsGet(tenantId, id)).then((found) => found.versions);

export const fetchDocumentLinks = (tenantId: string, id: string) =>
  see("the document's links", () => listDocumentLinksApiV1TenantsTenantIdDocumentsDocumentIdLinksGet(tenantId, id)).then((found) => found.links);

export const linkDocument = (tenantId: string, id: string, ownerType: string, ownerId: string) =>
  change("linking documents", () => addDocumentLinkApiV1TenantsTenantIdDocumentsDocumentIdLinksPost(tenantId, id, { owner_type: ownerType, owner_id: ownerId }));

export const unlinkDocument = (tenantId: string, id: string, linkId: string) =>
  change("removing a document's link", () => removeDocumentLinkApiV1TenantsTenantIdDocumentsDocumentIdLinksLinkIdDelete(tenantId, id, linkId)).then(
    (found) => found.links,
  );

/** What the upload route takes: at most 25 MB of PDF, PNG, JPEG, TIFF or text. */
export const UPLOAD_TYPES = ["application/pdf", "image/png", "image/jpeg", "image/tiff", "text/plain"];
export const UPLOAD_LIMIT = 25 * 1024 * 1024;

/** A file read as base64, for the upload route. */
export function readBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result ?? "");
      resolve(text.slice(text.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("The file could not be read."));
    reader.readAsDataURL(file);
  });
}

/** Hands the person a downloaded file. */
export function saveFile(file: DocumentFile) {
  const bytes = Uint8Array.from(atob(file.data), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: file.content_type }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.file_name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function sizeText(bytes: number | null): string {
  if (bytes === null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
