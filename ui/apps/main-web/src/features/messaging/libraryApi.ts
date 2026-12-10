import { errorFromBody } from "@connect/api-client";
import {
  addMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryPost,
  changeMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryTemplateIdPut,
  keepMessagingLibraryLetterApiV1TenantsTenantIdMessagingLibraryTemplateIdLetterKeepPost,
  listMessagingLibraryApiV1TenantsTenantIdMessagingLibraryGet,
  listMessagingLibraryVersionsApiV1TenantsTenantIdMessagingLibraryTemplateIdVersionsGet,
  makeMessagingLibraryDefaultApiV1TenantsTenantIdMessagingLibraryTemplateIdDefaultPost,
  previewMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryPreviewPost,
  restoreMessagingLibraryVersionApiV1TenantsTenantIdMessagingLibraryTemplateIdVersionsVersionRestorePost,
  switchMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryTemplateIdSwitchPost,
  type MessagingLibraryAddBody,
  type MessagingLibraryChangeBody,
  type MessagingLibraryKindModel,
  type MessagingLibraryPreviewModel,
  type MessagingLibraryTemplateModel,
  type MessagingLibraryVersionModel,
} from "@connect/api-contracts";
import { BFF_CSRF_HEADER } from "@connect/auth-core";

import { guarded } from "../../lib/access";
import { api } from "../../lib/api";

/** The template library's calls: the organization's own voice scripts and letters, their
 *  versions, a preview with made-up values, and a letter filled from a contact's record
 *  (a PDF, read as a file since the generated client reads only JSON). */

export type LibraryTemplate = MessagingLibraryTemplateModel;
export type LibraryVersion = MessagingLibraryVersionModel;
export type LibraryKind = MessagingLibraryKindModel;
export type LibraryPreview = MessagingLibraryPreviewModel;
export type LibraryInput = MessagingLibraryAddBody;
export type LibraryChange = MessagingLibraryChangeBody;

const see = <T>(what: string, call: () => Promise<T>) => guarded("messaging.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("messaging.templates.change", what, call);
const send = <T>(what: string, call: () => Promise<T>) => guarded("messaging.send", what, call);

export const fetchLibrary = (tenantId: string, kind: "voice" | "letter") =>
  see("the templates", () => listMessagingLibraryApiV1TenantsTenantIdMessagingLibraryGet(tenantId, { kind }));

export const addLibraryTemplate = (tenantId: string, input: LibraryInput) =>
  change("adding templates", () => addMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryPost(tenantId, input));

export const changeLibraryTemplate = (tenantId: string, id: string, input: LibraryChange) =>
  change("changing templates", () => changeMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryTemplateIdPut(tenantId, id, input));

export const fetchLibraryVersions = (tenantId: string, id: string) =>
  see("the versions", () => listMessagingLibraryVersionsApiV1TenantsTenantIdMessagingLibraryTemplateIdVersionsGet(tenantId, id)).then((found) => found.versions);

export const restoreLibraryVersion = (tenantId: string, id: string, version: number) =>
  change("going back to a version", () => restoreMessagingLibraryVersionApiV1TenantsTenantIdMessagingLibraryTemplateIdVersionsVersionRestorePost(tenantId, id, version));

export const switchLibraryTemplate = (tenantId: string, id: string, active: boolean) =>
  change("switching templates on or off", () => switchMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryTemplateIdSwitchPost(tenantId, id, { active }));

export const makeLibraryDefault = (tenantId: string, id: string) =>
  change("choosing the default template", () => makeMessagingLibraryDefaultApiV1TenantsTenantIdMessagingLibraryTemplateIdDefaultPost(tenantId, id));

export const previewLibrary = (tenantId: string, kind: "voice" | "letter", body: string, title = "") =>
  see("previews", () => previewMessagingLibraryTemplateApiV1TenantsTenantIdMessagingLibraryPreviewPost(tenantId, { kind, body, title }));

export const keepLetter = (tenantId: string, id: string, contactId: string, orderId = "") =>
  send("keeping letters", () =>
    keepMessagingLibraryLetterApiV1TenantsTenantIdMessagingLibraryTemplateIdLetterKeepPost(tenantId, id, orderId ? { contact_id: contactId, order_id: orderId } : { contact_id: contactId }),
  );

async function pdf(path: string, body: unknown): Promise<{ name: string; blob: Blob }> {
  const response = await fetch(api.url(path), {
    method: "POST",
    credentials: "include",
    headers: { accept: "application/pdf", "content-type": "application/json", ...BFF_CSRF_HEADER },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let answer: unknown;
    try {
      answer = await response.json();
    } catch {
      answer = undefined;
    }
    throw errorFromBody(response.status, answer, { correlationId: response.headers.get("x-request-id") ?? undefined });
  }
  const named = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
  return { name: named?.[1] ?? "letter.pdf", blob: await response.blob() };
}

/** A letter's wording printed with made-up values. */
export const previewLetterPdf = (tenantId: string, body: string, title: string) =>
  see("previews", () => pdf(`/tenants/${tenantId}/messaging/library/preview.pdf`, { kind: "letter", body, title }));

/** The letter filled from a contact's (and an order's) record. Nothing is kept. */
export const letterPdf = (tenantId: string, id: string, contactId: string, orderId = "") =>
  send("making letters", () => pdf(`/tenants/${tenantId}/messaging/library/${id}/letter`, orderId ? { contact_id: contactId, order_id: orderId } : { contact_id: contactId }));

/** Hands the person the file. */
export function saveFile(file: { name: string; blob: Blob }) {
  const url = URL.createObjectURL(file.blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
