import {
  acceptPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdAcceptPost,
  addPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPost,
  cancelPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdCancelPost,
  changePayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdPut,
  getPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdGet,
  listPayablesPurchaseHistoryApiV1TenantsTenantIdPayablesPurchasesPurchaseIdHistoryGet,
  listPayablesPurchasesApiV1TenantsTenantIdPayablesPurchasesGet,
  receivePayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdReceivePost,
  setPayablesPurchaseTrackingApiV1TenantsTenantIdPayablesPurchasesPurchaseIdTrackingPut,
  trackPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdTrackingStatusGet,
  trackPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdTrackingStatusGet,
  type ListPayablesPurchasesApiV1TenantsTenantIdPayablesPurchasesGetParams,
  type PayablesPurchaseLineBody,
  type PayablesPurchaseLineModel,
  type PayablesPurchaseModel,
  type PayablesTrackingAnswerModel,
  addPayablesBillApiV1TenantsTenantIdPayablesBillsPost,
  addPayablesPaymentApiV1TenantsTenantIdPayablesPaymentsPost,
  addPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPost,
  addPayablesReceiptApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdReceiptsPost,
  addPayablesVendorApiV1TenantsTenantIdPayablesVendorsPost,
  addPayablesVendorItemApiV1TenantsTenantIdPayablesVendorsVendorIdItemsPost,
  changePayablesVendorItemApiV1TenantsTenantIdPayablesVendorItemsVendorItemIdPut,
  copyPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdCopyPost,
  listPayablesVendorItemsApiV1TenantsTenantIdPayablesVendorItemsGet,
  sendPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdSendPost,
  setPayablesPurchaseOrderTrackingApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdTrackingPut,
  approvePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdApprovePost,
  approvePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdApprovePost,
  changePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdPut,
  changePayablesVendorApiV1TenantsTenantIdPayablesVendorsVendorIdPut,
  getPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdGet,
  getPayablesBillBalanceApiV1TenantsTenantIdPayablesBillsBillIdBalanceGet,
  getPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdGet,
  getPayablesSettingsApiV1TenantsTenantIdPayablesSettingsGet,
  getPayablesVendorApiV1TenantsTenantIdPayablesVendorsVendorIdGet,
  getPayablesVendorBalanceApiV1TenantsTenantIdPayablesVendorsVendorIdBalanceGet,
  listPayablesAgingApiV1TenantsTenantIdPayablesAgingGet,
  listPayablesBillHistoryApiV1TenantsTenantIdPayablesBillsBillIdHistoryGet,
  listPayablesVendorHistoryApiV1TenantsTenantIdPayablesVendorsVendorIdHistoryGet,
  listPayablesBillsApiV1TenantsTenantIdPayablesBillsGet,
  listPayablesLedgerApiV1TenantsTenantIdPayablesLedgerGet,
  listPayablesPaymentsApiV1TenantsTenantIdPayablesPaymentsGet,
  listPayablesPurchaseOrderHistoryApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdHistoryGet,
  listPayablesPurchaseOrdersApiV1TenantsTenantIdPayablesPurchaseOrdersGet,
  listPayablesReceiptsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdReceiptsGet,
  listPayablesVendorsApiV1TenantsTenantIdPayablesVendorsGet,
  matchPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdMatchPost,
  movePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdStatusPost,
  putPayablesSettingsApiV1TenantsTenantIdPayablesSettingsPut,
  schedulePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdSchedulePost,
  voidPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdVoidPost,
  voidPayablesPaymentApiV1TenantsTenantIdPayablesPaymentsPaymentIdVoidPost,
  type ListPayablesBillsApiV1TenantsTenantIdPayablesBillsGetParams,
  type ListPayablesLedgerApiV1TenantsTenantIdPayablesLedgerGetParams,
  type ListPayablesPaymentsApiV1TenantsTenantIdPayablesPaymentsGetParams,
  type ListPayablesPurchaseOrdersApiV1TenantsTenantIdPayablesPurchaseOrdersGetParams,
  type ListPayablesVendorsApiV1TenantsTenantIdPayablesVendorsGetParams,
  type PayablesAgingRowModel,
  type PayablesBillBody,
  type PayablesBillLineModel,
  type PayablesBillModel,
  type PayablesLedgerRowModel,
  type PayablesMoveModel,
  type PayablesPaymentBody,
  type PayablesPaymentModel,
  type PayablesPoBody,
  type PayablesPoLineBody,
  type PayablesPoLineModel,
  type PayablesPoModel,
  type PayablesReceiptModel,
  type PayablesReceiveBody,
  type PayablesSettingsModel,
  type PayablesVendorBalanceModel,
  type PayablesVendorBody,
  type PayablesVendorDetailModel,
  type PayablesVendorModel,
  type PayablesVendorItemBody,
  type PayablesVendorItemModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { ApiError } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/** The payables screens' calls: vendors, purchase orders and receiving, bills with the
 *  three-way match and approval, payments recorded, the ledger, aging and the settings.
 *  This module moves no money and keeps no bank details. */

export type Vendor = PayablesVendorModel;
export type VendorInput = Omit<PayablesVendorBody, "remittance_note">;
export type VendorBalance = PayablesVendorBalanceModel;
export type PurchaseOrder = PayablesPoModel;
export type PoLine = PayablesPoLineModel;
export type PoLineInput = PayablesPoLineBody;
export type PoInput = PayablesPoBody;
export type Receipt = PayablesReceiptModel;
export type ReceiveInput = PayablesReceiveBody;
export type Bill = PayablesBillModel;
export type BillLine = PayablesBillLineModel;
export type BillInput = PayablesBillBody;
export type Payment = PayablesPaymentModel;
export type PaymentInput = PayablesPaymentBody;
export type LedgerRow = PayablesLedgerRowModel;
export type AgingRow = PayablesAgingRowModel;
export type Move = PayablesMoveModel;
export type PayablesSettings = PayablesSettingsModel;
export type VendorItem = PayablesVendorItemModel;
export type VendorItemInput = PayablesVendorItemBody;
export type Purchase = PayablesPurchaseModel;
export type PurchaseLine = PayablesPurchaseLineModel;
export type PurchaseLineInput = PayablesPurchaseLineBody;
export type TrackingAnswer = PayablesTrackingAnswerModel;

/** A direct purchase: bought without a purchase order, not received until it is. */
export const PURCHASE_STATUS: Record<string, string> = {
  draft: "Not received",
  received: "Received",
  cancelled: "Cancelled",
};
export const CARRIER: Record<string, string> = {
  ups: "UPS",
  usps: "USPS",
  fedex: "FedEx",
};

export const PO_STATUS: Record<string, string> = {
  draft: "Draft",
  approved: "Approved",
  sent: "Sent",
  partly_received: "Partly received",
  received: "Received",
  closed: "Closed",
  cancelled: "Cancelled",
};
export const BILL_STATUS: Record<string, string> = { entered: "Entered", matched: "Matched", approved: "Approved", scheduled: "Scheduled", paid: "Paid", void: "Void", closed: "Closed, nothing owed" };
export const METHOD: Record<string, string> = { check: "Check", ach: "ACH", wire: "Wire", card: "Card", cash: "Cash", other: "Other" };
export const LEDGER_KIND: Record<string, string> = { bill: "Bill", payment: "Payment", credit: "Credit", credit_applied: "Credit applied", reversal: "Reversal" };
export const BUCKETS: { key: keyof AgingRow["buckets"]; label: string }[] = [
  { key: "current", label: "Not yet due" },
  { key: "days_1_30", label: "1-30 days late" },
  { key: "days_31_60", label: "31-60" },
  { key: "days_61_90", label: "61-90" },
  { key: "days_over_90", label: "Over 90" },
];

/** The roles of an organization; the settings may name others. */
export const ROLES: Record<string, string> = {
  owner: "Owner",
  admin: "Administrator",
  member: "Member",
};

/** Bills a payment may go to. */
export const PAYABLE = ["approved", "scheduled"] as const;

/** Purchase orders a bill may name. */
export const BILLABLE_PO = [
  "approved",
  "sent",
  "partly_received",
  "received",
] as const;

const see = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.change", what, call);
const pay = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.pay", what, call);
const setup = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.settings.change", what, call);

/** The code the API gives a refusal by payables' own rules (two people, the role's approval
 *  limit), apart from a missing permission (403 `permission_denied`). */
export const APPROVAL_REFUSED = "approval_refused";

/** A refusal by the module's own rules: shown in the API's words, not as a missing
 *  permission. */
export class RefusedError extends ApiError {
  constructor(message: string, correlationId?: string) {
    super(
      409,
      APPROVAL_REFUSED,
      message,
      correlationId ? { correlationId } : {},
    );
    this.name = "RefusedError";
  }
}

export const isRefused = (error: unknown): error is RefusedError =>
  error instanceof RefusedError;

/** An approval call: a missing `payables.approve` names the permission; the module's own
 *  refusal keeps its words. */
const approve = <T>(what: string, call: () => Promise<T>) =>
  guarded("payables.approve", what, async () => {
    try {
      return await call();
    } catch (caught: unknown) {
      if (caught instanceof ApiError && caught.code === APPROVAL_REFUSED) {
        throw new RefusedError(caught.message, caught.correlationId);
      }
      throw caught;
    }
  });

const one = <S extends string>(value: string | undefined): S[] | undefined =>
  value ? [value as S] : undefined;

/* ---------- vendors ---------- */

export interface VendorSearch {
  q?: string;
  /** "active", "inactive" or "" for both. */
  status?: string;
  created_from?: string;
  created_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export const fetchVendors = (
  tenantId: string,
  search: VendorSearch = {},
): Promise<Page<Vendor>> => {
  const { status, ...rest } = search;
  const params = only({
    ...rest,
  }) as ListPayablesVendorsApiV1TenantsTenantIdPayablesVendorsGetParams;
  if (status) params.active = status === "active";
  return see("the vendors", () =>
    listPayablesVendorsApiV1TenantsTenantIdPayablesVendorsGet(tenantId, params),
  ).then((found) => ({ rows: found.vendors, total: found.total }));
};

/** A vendor without its sealed remittance note, which no screen shows. */
function unsealed(found: PayablesVendorDetailModel): Vendor {
  const copy: Partial<PayablesVendorDetailModel> = { ...found };
  delete copy.remittance_note;
  return copy as Vendor;
}

export const fetchVendor = (tenantId: string, id: string): Promise<Vendor> =>
  see("this vendor", () =>
    getPayablesVendorApiV1TenantsTenantIdPayablesVendorsVendorIdGet(
      tenantId,
      id,
    ),
  ).then(unsealed);

/** The vendor's audit: added, which details changed (never their values), switched off
 *  or on. */
export const fetchVendorHistory = (tenantId: string, id: string) =>
  see("the vendor's history", () =>
    listPayablesVendorHistoryApiV1TenantsTenantIdPayablesVendorsVendorIdHistoryGet(
      tenantId,
      id,
    ),
  );

export const fetchVendorBalance = (tenantId: string, id: string) =>
  see("the vendor's balance", () =>
    getPayablesVendorBalanceApiV1TenantsTenantIdPayablesVendorsVendorIdBalanceGet(
      tenantId,
      id,
    ),
  );

function vendorBody(input: VendorInput): VendorInput {
  return {
    name: input.name.trim(),
    code: (input.code ?? "").trim(),
    email: (input.email ?? "").trim(),
    phone: (input.phone ?? "").trim(),
    addresses: (input.addresses ?? []).filter((address) =>
      address.line1.trim(),
    ),
    terms_days: input.terms_days ?? 30,
    currency: (input.currency ?? "USD").trim().toUpperCase(),
    tax_form_received: input.tax_form_received ?? false,
    remittance_secret_ref: (input.remittance_secret_ref ?? "").trim(),
    active: input.active ?? true,
  };
}

export const addVendor = (tenantId: string, input: VendorInput) =>
  change("adding vendors", () =>
    addPayablesVendorApiV1TenantsTenantIdPayablesVendorsPost(
      tenantId,
      vendorBody(input),
    ),
  ).then(unsealed);

/** Changes a vendor. The route replaces every field, so the sealed remittance note the
 *  vendor has is read and sent back unchanged; the screen never shows or edits it. */
export const saveVendor = (tenantId: string, id: string, input: VendorInput) =>
  change("changing vendors", async () => {
    const current =
      await getPayablesVendorApiV1TenantsTenantIdPayablesVendorsVendorIdGet(
        tenantId,
        id,
      );
    return changePayablesVendorApiV1TenantsTenantIdPayablesVendorsVendorIdPut(
      tenantId,
      id,
      { ...vendorBody(input), remittance_note: current.remittance_note },
    );
  }).then(unsealed);

/* ---------- purchase orders ---------- */

export interface PoSearch {
  q?: string;
  status?: string;
  vendor_id?: string;
  /** An item's purchase history: the orders with a line for it. */
  item_id?: string;
  created_from?: string;
  created_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type PoParams =
  ListPayablesPurchaseOrdersApiV1TenantsTenantIdPayablesPurchaseOrdersGetParams;

export const fetchPos = (
  tenantId: string,
  search: PoSearch = {},
  statuses?: readonly string[],
): Promise<Page<PurchaseOrder>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as PoParams;
  const chosen = statuses?.length ? [...statuses] : one<string>(status);
  if (chosen) params.status = chosen as PoParams["status"];
  return see("the purchase orders", () =>
    listPayablesPurchaseOrdersApiV1TenantsTenantIdPayablesPurchaseOrdersGet(
      tenantId,
      params,
    ),
  ).then((found) => ({ rows: found.purchase_orders, total: found.total }));
};

export const fetchPo = (tenantId: string, id: string) =>
  see("this purchase order", () =>
    getPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdGet(
      tenantId,
      id,
    ),
  );

export const fetchPoHistory = (tenantId: string, id: string) =>
  see("the order's history", () =>
    listPayablesPurchaseOrderHistoryApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdHistoryGet(
      tenantId,
      id,
    ),
  );

export const fetchReceipts = (tenantId: string, id: string) =>
  see("the order's receipts", () =>
    listPayablesReceiptsApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdReceiptsGet(
      tenantId,
      id,
    ),
  );

/** A line as the route takes it. A stock line keeps the purchase unit it was given; without
 *  one, the vendor's catalog and then the item say how many units it holds. */
function lineBody(line: PoLineInput): PoLineInput {
  if (!line.item_id)
    return {
      quantity: line.quantity,
      unit_cost: line.unit_cost,
      description: (line.description ?? "").trim(),
    };
  const body: PoLineInput = {
    item_id: line.item_id,
    quantity: line.quantity,
    unit_cost: line.unit_cost,
    description: (line.description ?? "").trim(),
  };
  if (line.units_per) body.units_per = line.units_per;
  if (line.purchase_unit) body.purchase_unit = line.purchase_unit;
  return body;
}

export const addPo = (tenantId: string, input: PoInput) => {
  const body: PoInput = {
    vendor_id: input.vendor_id,
    lines: input.lines.map(lineBody),
    notes: (input.notes ?? "").trim(),
  };
  if (input.currency) body.currency = input.currency;
  if (input.expected_on) body.expected_on = input.expected_on;
  return change("adding purchase orders", () =>
    addPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPost(
      tenantId,
      body,
    ),
  );
};

export const savePo = (
  tenantId: string,
  id: string,
  input: { expected_on?: string | null; notes?: string; lines: PoLineInput[] },
) =>
  change("changing purchase orders", () =>
    changePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdPut(
      tenantId,
      id,
      {
        expected_on: input.expected_on || null,
        notes: (input.notes ?? "").trim(),
        lines: input.lines.map(lineBody),
      },
    ),
  );

export const approvePo = (tenantId: string, id: string) =>
  approve("approving purchase orders", () =>
    approvePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdApprovePost(
      tenantId,
      id,
    ),
  );

export type PoMoveTo = "sent" | "closed" | "cancelled";

export const movePo = (
  tenantId: string,
  id: string,
  to: PoMoveTo,
  reason: string,
) => {
  const body: { to: PoMoveTo; reason?: string } = { to };
  if (reason.trim()) body.reason = reason.trim();
  return change("moving purchase orders", () =>
    movePayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdStatusPost(
      tenantId,
      id,
      body,
    ),
  );
};

/** How an order went to its vendor. Email, EDI and a portal go through the vendor
 *  ordering connection; "other" is a person saying they sent it by phone or on paper. */
export const SENT_VIA: Record<string, string> = {
  email: "Email",
  edi: "EDI",
  portal: "Vendor portal",
  other: "Phone or paper",
};
export type SendVia = "email" | "edi" | "portal" | "other";

export const sendPo = (
  tenantId: string,
  id: string,
  via: SendVia,
  to: string,
  reference: string,
) =>
  change("sending purchase orders", () =>
    sendPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdSendPost(
      tenantId,
      id,
      { via, to: to.trim(), reference: reference.trim() },
    ),
  );

export const copyPo = (tenantId: string, id: string) =>
  change("adding purchase orders", () =>
    copyPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdCopyPost(
      tenantId,
      id,
    ),
  );

/** Tracking numbers typed one a line or separated by commas, kept once each. */
export const trackingOf = (text: string): string[] => [
  ...new Set(
    text
      .split(/[\n,]/)
      .map((number) => number.trim())
      .filter(Boolean),
  ),
];

export const saveTracking = (tenantId: string, id: string, numbers: string[]) =>
  change("changing purchase orders", () =>
    setPayablesPurchaseOrderTrackingApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdTrackingPut(
      tenantId,
      id,
      { numbers },
    ),
  );

/* ---------- vendors' catalogs ---------- */

export const fetchVendorItems = (
  tenantId: string,
  search: { vendor_id?: string; item_id?: string; active_only?: boolean },
) =>
  see("the vendor catalog", () =>
    listPayablesVendorItemsApiV1TenantsTenantIdPayablesVendorItemsGet(
      tenantId,
      only({ ...search }),
    ),
  ).then((found) => found.vendor_items);

export const addVendorItem = (
  tenantId: string,
  vendorId: string,
  input: VendorItemInput,
) =>
  change("changing vendor catalogs", () =>
    addPayablesVendorItemApiV1TenantsTenantIdPayablesVendorsVendorIdItemsPost(
      tenantId,
      vendorId,
      input,
    ),
  );

export const saveVendorItem = (
  tenantId: string,
  id: string,
  input: VendorItemInput,
) =>
  change("changing vendor catalogs", () =>
    changePayablesVendorItemApiV1TenantsTenantIdPayablesVendorItemsVendorItemIdPut(
      tenantId,
      id,
      input,
    ),
  );

/** Receives goods into inventory. The key makes a second press give back the first
 *  receipt and move no stock again. Lines with nothing received are left out. */
export const receive = (tenantId: string, id: string, input: ReceiveInput) => {
  const body: ReceiveInput = {
    key: input.key,
    lines: input.lines
      .filter((line) => line.quantity > 0)
      .map((line) => {
        const sent: ReceiveInput["lines"][number] = {
          po_line_id: line.po_line_id,
          quantity: line.quantity,
        };
        if (line.lot?.trim()) sent.lot = line.lot.trim();
        if (line.expires_on) sent.expires_on = line.expires_on;
        if (line.serials?.length) sent.serials = line.serials;
        return sent;
      }),
  };
  if (input.location_id) body.location_id = input.location_id;
  if (input.received_on) body.received_on = input.received_on;
  return change("receiving goods", () =>
    addPayablesReceiptApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdReceiptsPost(
      tenantId,
      id,
      body,
    ),
  );
};

/** A fresh receipt key, once per receiving form. */
export const receiptKey = (): string =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `receipt-${Date.now()}-${Math.floor(Math.random() * 1e9)}`;

/* ---------- bills ---------- */

export interface BillSearch {
  q?: string;
  status?: string;
  vendor_id?: string;
  po_id?: string;
  bill_from?: string;
  bill_to?: string;
  due_from?: string;
  due_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type BillParams = ListPayablesBillsApiV1TenantsTenantIdPayablesBillsGetParams;

export const fetchBills = (
  tenantId: string,
  search: BillSearch = {},
  statuses?: readonly string[],
): Promise<Page<Bill>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as BillParams;
  const chosen = statuses?.length ? [...statuses] : one<string>(status);
  if (chosen) params.status = chosen as BillParams["status"];
  return see("the bills", () =>
    listPayablesBillsApiV1TenantsTenantIdPayablesBillsGet(tenantId, params),
  ).then((found) => ({ rows: found.bills, total: found.total }));
};

export const fetchBill = (tenantId: string, id: string) =>
  see("this bill", () =>
    getPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdGet(tenantId, id),
  );

export const fetchBillBalance = (tenantId: string, id: string) =>
  see("the bill's balance", () =>
    getPayablesBillBalanceApiV1TenantsTenantIdPayablesBillsBillIdBalanceGet(
      tenantId,
      id,
    ),
  ).then((found) => found.balance);

export const fetchBillHistory = (tenantId: string, id: string) =>
  see("the bill's history", () =>
    listPayablesBillHistoryApiV1TenantsTenantIdPayablesBillsBillIdHistoryGet(
      tenantId,
      id,
    ),
  );

export const addBill = (tenantId: string, input: BillInput) => {
  const body: BillInput = {
    vendor_id: input.vendor_id,
    invoice_number: input.invoice_number.trim(),
    bill_date: input.bill_date,
    notes: (input.notes ?? "").trim(),
    lines: input.lines.map((line) => {
      const out: BillInput["lines"][number] = {
        quantity: line.quantity,
        unit_cost: line.unit_cost,
        description: (line.description ?? "").trim(),
      };
      if (line.po_line_id) out.po_line_id = line.po_line_id;
      if (line.modifiers?.length) out.modifiers = line.modifiers;
      return out;
    }),
  };
  if (input.patient) body.patient = input.patient;
  if (input.due_date) body.due_date = input.due_date;
  if (input.currency) body.currency = input.currency;
  if (input.po_id) body.po_id = input.po_id;
  return change("entering bills", () =>
    addPayablesBillApiV1TenantsTenantIdPayablesBillsPost(tenantId, body),
  );
};

export const matchBill = (tenantId: string, id: string) =>
  change("matching bills", () =>
    matchPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdMatchPost(
      tenantId,
      id,
    ),
  );

/** Takes a bill that does not match (or names no order) as it is, saying why. */
export const acceptBill = (tenantId: string, id: string, reason: string) =>
  approve("accepting bills as they are", () =>
    acceptPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdAcceptPost(
      tenantId,
      id,
      { reason: reason.trim() },
    ),
  );

export const approveBill = (tenantId: string, id: string) =>
  approve("approving bills", () =>
    approvePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdApprovePost(
      tenantId,
      id,
    ),
  );

export const voidBill = (tenantId: string, id: string, reason: string) =>
  approve("voiding bills", () =>
    voidPayablesBillApiV1TenantsTenantIdPayablesBillsBillIdVoidPost(
      tenantId,
      id,
      { reason: reason.trim() },
    ),
  );

export const scheduleBill = (tenantId: string, id: string, payOn: string) =>
  pay("scheduling payments", () =>
    schedulePayablesBillApiV1TenantsTenantIdPayablesBillsBillIdSchedulePost(
      tenantId,
      id,
      { pay_on: payOn },
    ),
  );

/* ---------- payments ---------- */

export interface PaymentSearch {
  q?: string;
  method?: string;
  vendor_id?: string;
  paid_from?: string;
  paid_to?: string;
  /** "voided", "live" or "" for both. */
  voided?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export const fetchPayments = (
  tenantId: string,
  search: PaymentSearch = {},
): Promise<Page<Payment>> => {
  const { method, voided, ...rest } = search;
  const params = only({
    ...rest,
  }) as ListPayablesPaymentsApiV1TenantsTenantIdPayablesPaymentsGetParams;
  if (method) params.method = [method as Payment["method"]];
  if (voided) params.voided = voided === "voided";
  return see("the payments", () =>
    listPayablesPaymentsApiV1TenantsTenantIdPayablesPaymentsGet(
      tenantId,
      params,
    ),
  ).then((found) => ({ rows: found.payments, total: found.total }));
};

/** Records a payment a person made outside this system. Bills with no amount are left
 *  out. Nothing is sent to a bank. */
export const recordPayment = (tenantId: string, input: PaymentInput) => {
  const body: PaymentInput = {
    vendor_id: input.vendor_id,
    paid_on: input.paid_on,
    method: input.method,
    reference: (input.reference ?? "").trim(),
    lines: input.lines.filter((line) => line.amount > 0),
  };
  if (input.currency) body.currency = input.currency;
  if (input.comments?.trim()) body.comments = input.comments.trim();
  return pay("recording payments", () =>
    addPayablesPaymentApiV1TenantsTenantIdPayablesPaymentsPost(tenantId, body),
  );
};

export const voidPayment = (tenantId: string, id: string, reason: string) =>
  pay("voiding payments", () =>
    voidPayablesPaymentApiV1TenantsTenantIdPayablesPaymentsPaymentIdVoidPost(
      tenantId,
      id,
      { reason: reason.trim() },
    ),
  );

/* ---------- ledger and aging ---------- */

export interface LedgerSearch {
  vendor_id?: string;
  bill_id?: string;
  kind?: string;
  at_from?: string;
  at_to?: string;
  limit?: number;
  offset?: number;
}

export const fetchLedger = (
  tenantId: string,
  search: LedgerSearch = {},
): Promise<Page<LedgerRow>> => {
  const { kind, ...rest } = search;
  const params = only({
    ...rest,
  }) as ListPayablesLedgerApiV1TenantsTenantIdPayablesLedgerGetParams;
  if (kind) params.kind = [kind as LedgerRow["kind"]];
  return see("the ledger", () =>
    listPayablesLedgerApiV1TenantsTenantIdPayablesLedgerGet(tenantId, params),
  ).then((found) => ({ rows: found.rows, total: found.total }));
};

export const fetchAging = (
  tenantId: string,
  search: {
    as_of?: string;
    sort?: string;
    limit?: number;
    offset?: number;
  } = {},
) =>
  see("the aging", () =>
    listPayablesAgingApiV1TenantsTenantIdPayablesAgingGet(
      tenantId,
      only({ ...search }) as Parameters<
        typeof listPayablesAgingApiV1TenantsTenantIdPayablesAgingGet
      >[1],
    ),
  );

/* ---------- settings ---------- */

export const fetchSettings = (tenantId: string) =>
  see("the payables settings", () =>
    getPayablesSettingsApiV1TenantsTenantIdPayablesSettingsGet(tenantId),
  );

export const saveSettings = (tenantId: string, value: PayablesSettings) =>
  setup("changing the payables settings", () =>
    putPayablesSettingsApiV1TenantsTenantIdPayablesSettingsPut(tenantId, {
      currency: value.currency.trim().toUpperCase(),
      approval_limits: value.approval_limits,
      same_person_limit: value.same_person_limit,
      quantity_tolerance_percent: value.quantity_tolerance_percent,
      price_tolerance_percent: value.price_tolerance_percent,
      price_tolerance_amount: value.price_tolerance_amount,
      alerts: value.alerts,
    }),
  );

/* ---------- the three-way match, line by line ---------- */

export interface MatchLine {
  line: BillLine;
  ordered: PoLine | null;
  /** Billed less received, for a line of the order. */
  quantityOver: number | null;
  /** Billed less ordered, each, in minor units. */
  costOver: number | null;
  /** The API's words about this line. */
  issues: string[];
}

/** Lays the bill's lines beside the order's, with the differences, and hands each of the
 *  API's issues to the line it names ("line 2 costs ...", "order line 1 is billed for
 *  ..."). The match itself is the API's: nothing here decides whether a line matches. */
export function matchLines(
  bill: Pick<Bill, "lines" | "issues">,
  po: Pick<PurchaseOrder, "lines"> | null,
): { lines: MatchLine[]; general: string[] } {
  const used = new Set<string>();
  const lines = bill.lines.map((line) => {
    const ordered =
      po?.lines.find((item) => item.id === line.po_line_id) ?? null;
    const mine = bill.issues.filter(
      (issue) =>
        issue.startsWith(`line ${line.line_no} `) ||
        (ordered !== null &&
          issue.startsWith(`order line ${ordered.line_no} `)),
    );
    mine.forEach((issue) => used.add(issue));
    return {
      line,
      ordered,
      quantityOver: ordered ? line.quantity - ordered.received : null,
      costOver: ordered ? line.unit_cost - ordered.unit_cost : null,
      issues: mine,
    };
  });
  return { lines, general: bill.issues.filter((issue) => !used.has(issue)) };
}

/** "Draft to Approved". */
export const moveText = (move: Move, labels: Record<string, string>) =>
  [
    move.from_status ? (labels[move.from_status] ?? move.from_status) : "",
    labels[move.to_status] ?? move.to_status,
  ]
    .filter(Boolean)
    .join(" to ");

/* ---------- direct purchases ---------- */

export interface PurchaseSearch {
  q?: string;
  status?: string;
  vendor_id?: string;
  /** An item's purchase history: the purchases with a line for it. */
  item_id?: string;
  purchased_from?: string;
  purchased_to?: string;
  limit?: number;
  offset?: number;
}

type PurchaseParams =
  ListPayablesPurchasesApiV1TenantsTenantIdPayablesPurchasesGetParams;

export const fetchPurchases = (
  tenantId: string,
  search: PurchaseSearch = {},
): Promise<Page<Purchase>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as PurchaseParams;
  if (status) params.status = [status] as PurchaseParams["status"];
  return see("the purchases", () =>
    listPayablesPurchasesApiV1TenantsTenantIdPayablesPurchasesGet(
      tenantId,
      params,
    ),
  ).then((found) => ({ rows: found.purchases, total: found.total }));
};

export const fetchPurchase = (tenantId: string, id: string) =>
  see("this purchase", () =>
    getPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdGet(
      tenantId,
      id,
    ),
  );

export const fetchPurchaseHistory = (tenantId: string, id: string) =>
  see("the purchase's history", () =>
    listPayablesPurchaseHistoryApiV1TenantsTenantIdPayablesPurchasesPurchaseIdHistoryGet(
      tenantId,
      id,
    ),
  );

function purchaseLineBody(line: PurchaseLineInput): PurchaseLineInput {
  const body: PurchaseLineInput = { ...lineBody(line) };
  if (line.item_id) {
    if (line.lot?.trim()) body.lot = line.lot.trim();
    if (line.expires_on) body.expires_on = line.expires_on;
    if (line.serials?.length) body.serials = line.serials;
  }
  return body;
}

export interface PurchaseInput {
  vendor_id: string;
  currency?: string;
  purchased_on: string;
  location_id: string | null;
  vendor_reference: string;
  notes: string;
  tracking: string[];
  lines: PurchaseLineInput[];
}

/** Adds a purchase as not received; `receive` puts its stock lines into inventory at once. */
export const addPurchase = (
  tenantId: string,
  input: PurchaseInput,
  receive: boolean,
) =>
  change("adding purchases", () =>
    addPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPost(tenantId, {
      vendor_id: input.vendor_id,
      currency: input.currency || null,
      purchased_on: input.purchased_on || null,
      location_id: input.location_id || null,
      vendor_reference: input.vendor_reference.trim(),
      notes: input.notes.trim(),
      tracking: input.tracking,
      lines: input.lines.map(purchaseLineBody),
      receive,
    }),
  );

export const savePurchase = (
  tenantId: string,
  id: string,
  input: Omit<PurchaseInput, "vendor_id" | "currency">,
) =>
  change("changing purchases", () =>
    changePayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdPut(
      tenantId,
      id,
      {
        purchased_on: input.purchased_on,
        location_id: input.location_id || null,
        vendor_reference: input.vendor_reference.trim(),
        notes: input.notes.trim(),
        tracking: input.tracking,
        lines: input.lines.map(purchaseLineBody),
      },
    ),
  );

/** Puts every stock line into inventory; asked twice, it moves no stock again. */
export const receivePurchase = (
  tenantId: string,
  id: string,
  locationId: string | null,
) =>
  change("receiving purchases", () =>
    receivePayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdReceivePost(
      tenantId,
      id,
      { location_id: locationId || null },
    ),
  );

export const cancelPurchase = (tenantId: string, id: string, reason: string) =>
  change("cancelling purchases", () =>
    cancelPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdCancelPost(
      tenantId,
      id,
      { reason: reason.trim() },
    ),
  );

export const savePurchaseTracking = (
  tenantId: string,
  id: string,
  numbers: string[],
) =>
  change("changing purchases", () =>
    setPayablesPurchaseTrackingApiV1TenantsTenantIdPayablesPurchasesPurchaseIdTrackingPut(
      tenantId,
      id,
      { numbers },
    ),
  );

/** Where each tracking number is now, asked of the carrier each time. Nothing is kept. */
export const trackPurchase = (tenantId: string, id: string) =>
  see("the tracking", () =>
    trackPayablesPurchaseApiV1TenantsTenantIdPayablesPurchasesPurchaseIdTrackingStatusGet(
      tenantId,
      id,
    ),
  );

export const trackPo = (tenantId: string, id: string) =>
  see("the tracking", () =>
    trackPayablesPurchaseOrderApiV1TenantsTenantIdPayablesPurchaseOrdersPoIdTrackingStatusGet(
      tenantId,
      id,
    ),
  );

/** "case of 10", or the unit's name alone when it holds one. */
export const buyingText = (line: {
  purchase_unit: string;
  units_per: number;
}): string =>
  line.units_per > 1
    ? `${line.purchase_unit || "pack"} of ${line.units_per}`
    : line.purchase_unit;
