import {
  addPayablesBillNoteApiV1TenantsTenantIdPayablesBillsBillIdNotesPost,
  addPayablesOrderLinkApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksPost,
  addPayablesVendorNoteApiV1TenantsTenantIdPayablesVendorsVendorIdNotesPost,
  adjustPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdAdjustmentsPost,
  closePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdClosePost,
  enterPayablesBillCheckedApiV1TenantsTenantIdPayablesBillsCheckedPost,
  enterPayablesBillFromPagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdBillPost,
  findPayablesOrdersApiV1TenantsTenantIdPayablesOrderMatchesGet,
  getPayablesInvoiceFileApiV1TenantsTenantIdPayablesInvoiceFilesFileIdGet,
  getPayablesInvoiceFileContentApiV1TenantsTenantIdPayablesInvoiceFilesFileIdContentGet,
  getPayablesInvoiceRulesApiV1TenantsTenantIdPayablesInvoiceRulesGet,
  getPayablesVendorStatementApiV1TenantsTenantIdPayablesVendorsVendorIdStatementGet,
  listPayablesAdjustmentReasonsApiV1TenantsTenantIdPayablesAdjustmentReasonsGet,
  listPayablesBillAdjustmentsApiV1TenantsTenantIdPayablesBillsBillIdAdjustmentsGet,
  listPayablesBillInvoiceFilesApiV1TenantsTenantIdPayablesBillsBillIdInvoiceFilesGet,
  listPayablesBillNotesApiV1TenantsTenantIdPayablesBillsBillIdNotesGet,
  listPayablesInvoiceFilesApiV1TenantsTenantIdPayablesInvoiceFilesGet,
  listPayablesOrderLinksApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksGet,
  listPayablesOrderLinksOfBillsApiV1TenantsTenantIdPayablesOrderLinksGet,
  listPayablesVendorNotesApiV1TenantsTenantIdPayablesVendorsVendorIdNotesGet,
  readPayablesInvoicePagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdReadPost,
  rejectPayablesInvoicePagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdRejectPost,
  removePayablesOrderLinkApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksLinkIdDelete,
  savePayablesInvoiceRulesApiV1TenantsTenantIdPayablesInvoiceRulesPut,
  uploadPayablesInvoiceFileApiV1TenantsTenantIdPayablesInvoiceFilesPost,
  type PayablesAdjustmentModel,
  type PayablesBillEntryBody,
  type PayablesBillPatientModel,
  type PayablesInvoiceDraftModel,
  type PayablesInvoiceFileDetail,
  type PayablesInvoiceFileModel,
  type PayablesInvoicePageModel,
  type PayablesInvoiceRulesModel,
  type PayablesInvoiceUploadBodyContentType,
  type PayablesNoteModel,
  type PayablesOrderLinkModel,
  type PayablesOrderMatchModel,
  type PayablesReasonOption,
  type PayablesStatementResponse,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** Invoice files from outside providers and vendors (claim forms too), read into a draft a
 *  person checks; notes; adjustments by reason; bill lines linked to orders; closing a
 *  bill with nothing owed; the organization's invoice rules; a vendor's statement. */

export type InvoiceFile = PayablesInvoiceFileModel;
export type InvoiceFileDetail = PayablesInvoiceFileDetail;
export type InvoicePage = PayablesInvoicePageModel;
export type InvoiceDraft = PayablesInvoiceDraftModel;
export type Note = PayablesNoteModel;
export type Adjustment = PayablesAdjustmentModel;
export type OrderLink = PayablesOrderLinkModel;
export type OrderMatch = PayablesOrderMatchModel;
export type InvoiceRules = PayablesInvoiceRulesModel;
export type Statement = PayablesStatementResponse;
export type ReasonOption = PayablesReasonOption;
export type BillEntry = PayablesBillEntryBody;
export type BillPatient = PayablesBillPatientModel;

export const GENDER: Record<string, string> = { male: "Male", female: "Female", other: "Other", unknown: "Unknown" };

export const FILE_STATUS: Record<string, string> = { received: "Received", in_review: "In review", done: "Done", rejected: "Rejected" };
export const PAGE_STATUS: Record<string, string> = { waiting: "Waiting", billed: "Billed", rejected: "Rejected" };
export const FILE_TYPES = ["application/pdf", "image/tiff", "image/png", "image/jpeg"] as const;
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
export const DUPLICATE_WORDS = "same date and amount";

const see = <T>(what: string, call: () => Promise<T>) => guarded("payables.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("payables.change", what, call);
const approve = <T>(what: string, call: () => Promise<T>) => guarded("payables.approve", what, call);
const settings = <T>(what: string, call: () => Promise<T>) => guarded("payables.settings.change", what, call);

/* ---------- files ---------- */

export const fetchInvoiceFiles = (tenantId: string, search: { status?: string; vendor_id?: string; limit?: number; offset?: number } = {}): Promise<Page<InvoiceFile>> =>
  see("invoice files", () =>
    listPayablesInvoiceFilesApiV1TenantsTenantIdPayablesInvoiceFilesGet(
      tenantId,
      only({ status: (search.status || undefined) as InvoiceFile["status"] | undefined, vendor_id: search.vendor_id || undefined, limit: search.limit, offset: search.offset }),
    ),
  ).then((found) => ({ rows: found.files, total: found.total }));

/** The invoice files whose pages became this bill. */
export const fetchBillFiles = (tenantId: string, billId: string) =>
  see("the bill's invoice files", () => listPayablesBillInvoiceFilesApiV1TenantsTenantIdPayablesBillsBillIdInvoiceFilesGet(tenantId, billId));

export const fetchInvoiceFile = (tenantId: string, id: string) => see("this invoice file", () => getPayablesInvoiceFileApiV1TenantsTenantIdPayablesInvoiceFilesFileIdGet(tenantId, id));

/** The file's bytes as a blob, to show beside the pages. */
export const fetchInvoiceContent = (tenantId: string, id: string) =>
  see("the invoice file", () => getPayablesInvoiceFileContentApiV1TenantsTenantIdPayablesInvoiceFilesFileIdContentGet(tenantId, id)).then((found) => {
    const binary = atob(found.data_base64);
    const bytes = new Uint8Array(binary.length);
    for (let at = 0; at < binary.length; at += 1) bytes[at] = binary.charCodeAt(at);
    return { name: found.name, type: found.content_type, blob: new Blob([bytes], { type: found.content_type }) };
  });

const base64Of = (buffer: ArrayBuffer): string => {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
};

/** Why a chosen file is refused before it is sent, or "". */
export function fileProblem(file: { name: string; size: number; type: string }): string {
  if (!(FILE_TYPES as readonly string[]).includes(file.type)) return "Choose a PDF, TIFF, PNG or JPEG file.";
  if (!file.size) return "The file is empty.";
  if (file.size > MAX_FILE_BYTES) return "The file is larger than 20 MB.";
  return "";
}

export const uploadInvoiceFile = async (tenantId: string, file: File, vendorId: string) => {
  const data = base64Of(await file.arrayBuffer());
  return change("uploading invoice files", () =>
    uploadPayablesInvoiceFileApiV1TenantsTenantIdPayablesInvoiceFilesPost(tenantId, {
      name: file.name,
      content_type: file.type as PayablesInvoiceUploadBodyContentType,
      data_base64: data,
      vendor_id: vendorId || null,
    }),
  );
};

export const rejectPages = (tenantId: string, id: string, pages: number[], reason: string) =>
  change("rejecting invoice pages", () => rejectPayablesInvoicePagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdRejectPost(tenantId, id, { pages, reason: reason.trim() }));

export const readPages = (tenantId: string, id: string, pages: number[]) =>
  change("reading invoice pages", () => readPayablesInvoicePagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdReadPost(tenantId, id, { pages }));

const entryBody = (input: BillEntry): BillEntry => ({
  ...input,
  invoice_number: input.invoice_number.trim(),
  notes: (input.notes ?? "").trim(),
  due_date: input.due_date || null,
  po_id: input.po_id || null,
  currency: input.currency || null,
});

export const billFromPages = (tenantId: string, id: string, pages: number[], input: BillEntry) =>
  change("entering bills", () => enterPayablesBillFromPagesApiV1TenantsTenantIdPayablesInvoiceFilesFileIdBillPost(tenantId, id, { ...entryBody(input), pages }));

/** A bill entered by hand, after the organization's duplicate rule. */
export const enterBill = (tenantId: string, input: BillEntry) => change("entering bills", () => enterPayablesBillCheckedApiV1TenantsTenantIdPayablesBillsCheckedPost(tenantId, entryBody(input)));

/** True when the refusal is the same-date same-amount rule, which a person may answer. */
export const isLikelyDuplicate = (error: unknown) => error instanceof Error && error.message.includes(DUPLICATE_WORDS);

/* ---------- notes ---------- */

export const fetchNotes = (tenantId: string, kind: "vendor" | "bill", id: string) =>
  see("the notes", () => (kind === "vendor" ? listPayablesVendorNotesApiV1TenantsTenantIdPayablesVendorsVendorIdNotesGet(tenantId, id) : listPayablesBillNotesApiV1TenantsTenantIdPayablesBillsBillIdNotesGet(tenantId, id)));

export const addNote = (tenantId: string, kind: "vendor" | "bill", id: string, text: string) =>
  change("adding notes", () =>
    kind === "vendor"
      ? addPayablesVendorNoteApiV1TenantsTenantIdPayablesVendorsVendorIdNotesPost(tenantId, id, { text: text.trim() })
      : addPayablesBillNoteApiV1TenantsTenantIdPayablesBillsBillIdNotesPost(tenantId, id, { text: text.trim() }),
  );

/* ---------- adjustments, order links, closing ---------- */

export const fetchReasons = (tenantId: string) => see("the adjustment reasons", () => listPayablesAdjustmentReasonsApiV1TenantsTenantIdPayablesAdjustmentReasonsGet(tenantId));

export const fetchAdjustments = (tenantId: string, billId: string) => see("the adjustments", () => listPayablesBillAdjustmentsApiV1TenantsTenantIdPayablesBillsBillIdAdjustmentsGet(tenantId, billId));

export const adjustBill = (tenantId: string, billId: string, input: { amount: number; reason: string; line_id: string | null; note: string }) =>
  change("adjusting bills", () => adjustPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdAdjustmentsPost(tenantId, billId, { ...input, note: input.note.trim() }));

export const fetchLinks = (tenantId: string, billId: string) => see("the order links", () => listPayablesOrderLinksApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksGet(tenantId, billId));

/** The order links of many bills (at most 200), each with whom the order is for, its
 *  type and its claims. */
export const fetchLinksOfBills = (tenantId: string, billIds: string[]): Promise<OrderLink[]> =>
  billIds.length
    ? see("the order links", () => listPayablesOrderLinksOfBillsApiV1TenantsTenantIdPayablesOrderLinksGet(tenantId, { bill_id: billIds.slice(0, 200) }))
    : Promise.resolve([]);

/** Line modifiers from "NU, KX" or "nu kx": upper case, each once, at most four. */
export function modifiersOf(text: string): string[] {
  const found: string[] = [];
  for (const part of text.split(/[\s,]+/)) {
    const code = part.trim().toUpperCase();
    if (code && !found.includes(code)) found.push(code);
  }
  return found;
}

/** Why typed modifiers are refused, or "". */
export function modifiersProblem(codes: string[]): string {
  if (codes.length > 4) return "A line has at most four modifiers.";
  const bad = codes.find((code) => !/^[A-Z0-9]{2}$/.test(code));
  return bad ? `Modifier ${bad} is two letters or digits.` : "";
}

export const findOrders = (tenantId: string, number: string) => see("orders", () => findPayablesOrdersApiV1TenantsTenantIdPayablesOrderMatchesGet(tenantId, { number: number.trim() }));

export const linkOrder = (tenantId: string, billId: string, input: { line_id: string; order_id: string; order_item_id: string | null }) =>
  change("linking bills to orders", () => addPayablesOrderLinkApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksPost(tenantId, billId, input));

export const unlinkOrder = (tenantId: string, billId: string, linkId: string) =>
  change("linking bills to orders", () => removePayablesOrderLinkApiV1TenantsTenantIdPayablesBillsBillIdOrderLinksLinkIdDelete(tenantId, billId, linkId));

export const closeBill = (tenantId: string, billId: string, reason: string) =>
  approve("closing bills without a payable", () => closePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdClosePost(tenantId, billId, { reason: reason.trim() }));

/* ---------- rules and statement ---------- */

export const fetchRules = (tenantId: string) => see("the invoice rules", () => getPayablesInvoiceRulesApiV1TenantsTenantIdPayablesInvoiceRulesGet(tenantId));

export const saveRules = (tenantId: string, input: { required: string[]; same_amount_check: boolean }) =>
  settings("changing the invoice rules", () => savePayablesInvoiceRulesApiV1TenantsTenantIdPayablesInvoiceRulesPut(tenantId, input));

export const fetchStatement = (tenantId: string, vendorId: string, start: string, end: string) =>
  see("the vendor's statement", () => getPayablesVendorStatementApiV1TenantsTenantIdPayablesVendorsVendorIdStatementGet(tenantId, vendorId, { start, end }));

/** Page numbers as a short list: "1-3, 5". */
export function pagesText(pages: number[]): string {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  const parts: string[] = [];
  for (let at = 0; at < sorted.length; at += 1) {
    const start = sorted[at] ?? 0;
    let end: number = start;
    while (at + 1 < sorted.length && sorted[at + 1] === end + 1) end = sorted[++at] ?? end;
    parts.push(start === end ? String(start) : `${start}-${end}`);
  }
  return parts.join(", ");
}
