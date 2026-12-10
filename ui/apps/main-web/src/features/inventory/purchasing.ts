import {
  addPayablesPoNoteApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdNotesPost,
  addPayablesPurchaseNoteApiV1TenantsTenantIdPayablesPurchasesPurchaseIdNotesPost,
  getPayablesPoDetailsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsGet,
  getPayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorsVendorIdDetailsGet,
  listPayablesPoDetailHistoryApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsHistoryGet,
  listPayablesPoDetailsApiV1TenantsTenantIdPayablesPoDetailsGet,
  listPayablesPoNotesApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdNotesGet,
  listPayablesPurchaseNotesApiV1TenantsTenantIdPayablesPurchasesPurchaseIdNotesGet,
  listPayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorDetailsGet,
  listPayablesVendorHistoryApiV1TenantsTenantIdPayablesVendorsVendorIdHistoryGet,
  savePayablesPoDetailsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsPut,
  savePayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorsVendorIdDetailsPut,
  type PayablesDetailChangeModel,
  type PayablesPoDetailsModel,
  type PayablesRecordNoteModel,
  type PayablesVendorDetailsModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";

/** What the old Inventory screens keep about a vendor or a purchase order besides the
 *  payables record itself, their change history, and notes on orders and purchases. */

export type VendorDetails = Required<PayablesVendorDetailsModel>;
export type PoDetails = PayablesPoDetailsModel;
export type DetailChange = PayablesDetailChangeModel;
export type RecordNote = PayablesRecordNoteModel;

export const BLANK_VENDOR_DETAILS: VendorDetails = {
  company_type: "",
  website: "",
  contact_name: "",
  fax: "",
};

export const CARRIER_TEXT: Record<string, string> = {
  ups: "UPS",
  usps: "USPS",
  fedex: "FedEx",
  other: "Other",
};

const see = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.change", what, call);

export const fetchVendorDetails = (tenantId: string, vendorId: string) =>
  see("the vendor's details", () =>
    getPayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorsVendorIdDetailsGet(
      tenantId,
      vendorId,
    ),
  ).then((found) => ({ ...BLANK_VENDOR_DETAILS, ...found }));

export const saveVendorDetails = (
  tenantId: string,
  vendorId: string,
  details: VendorDetails,
) =>
  change("changing vendors", () =>
    savePayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorsVendorIdDetailsPut(
      tenantId,
      vendorId,
      {
        company_type: details.company_type,
        website: details.website.trim(),
        contact_name: details.contact_name.trim(),
        fax: details.fax.trim(),
      },
    ),
  );

/** The details of many vendors at once (at most 200), by vendor id. */
export const fetchManyVendorDetails = async (
  tenantId: string,
  vendorIds: string[],
): Promise<Map<string, VendorDetails>> => {
  const ids = [...new Set(vendorIds)].slice(0, 200);
  if (!ids.length) return new Map();
  const found = await see("the vendors' details", () =>
    listPayablesVendorDetailsApiV1TenantsTenantIdPayablesVendorDetailsGet(tenantId, {
      vendor_id: ids,
    }),
  );
  return new Map(
    found.details.map((entry) => [
      entry.vendor_id,
      { ...BLANK_VENDOR_DETAILS, ...entry.details },
    ]),
  );
};

/** The vendor's audit: added, which fields and details changed (never their values),
 *  switched off or on. */
export const fetchVendorHistory = (tenantId: string, vendorId: string) =>
  see("the vendor's history", () =>
    listPayablesVendorHistoryApiV1TenantsTenantIdPayablesVendorsVendorIdHistoryGet(
      tenantId,
      vendorId,
    ),
  );

export const fetchPoDetails = (tenantId: string, poId: string) =>
  see("the order's details", () =>
    getPayablesPoDetailsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsGet(
      tenantId,
      poId,
    ),
  );

/** The details of many orders at once (at most 200), by order id. */
export const fetchManyPoDetails = async (
  tenantId: string,
  poIds: string[],
): Promise<Map<string, PoDetails>> => {
  const ids = [...new Set(poIds)].slice(0, 200);
  if (!ids.length) return new Map();
  const found = await see("the orders' details", () =>
    listPayablesPoDetailsApiV1TenantsTenantIdPayablesPoDetailsGet(tenantId, {
      po_id: ids,
    }),
  );
  return new Map(found.details.map((entry) => [entry.po_id, entry.details]));
};

export const savePoDetails = (
  tenantId: string,
  poId: string,
  details: PoDetails,
) =>
  change("changing purchase orders", () =>
    savePayablesPoDetailsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsPut(
      tenantId,
      poId,
      details,
    ),
  );

export const fetchPoDetailHistory = (tenantId: string, poId: string) =>
  see("the order's history", () =>
    listPayablesPoDetailHistoryApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdDetailsHistoryGet(
      tenantId,
      poId,
    ),
  );

export const fetchPoNotes = (tenantId: string, poId: string) =>
  see("the order's notes", () =>
    listPayablesPoNotesApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdNotesGet(
      tenantId,
      poId,
    ),
  );

export const addPoNote = (tenantId: string, poId: string, text: string) =>
  change("adding notes", () =>
    addPayablesPoNoteApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdNotesPost(
      tenantId,
      poId,
      { text: text.trim() },
    ),
  );

export const fetchPurchaseNotes = (tenantId: string, purchaseId: string) =>
  see("the purchase's notes", () =>
    listPayablesPurchaseNotesApiV1TenantsTenantIdPayablesPurchasesPurchaseIdNotesGet(
      tenantId,
      purchaseId,
    ),
  );

export const addPurchaseNote = (
  tenantId: string,
  purchaseId: string,
  text: string,
) =>
  change("adding notes", () =>
    addPayablesPurchaseNoteApiV1TenantsTenantIdPayablesPurchasesPurchaseIdNotesPost(
      tenantId,
      purchaseId,
      { text: text.trim() },
    ),
  );
