import {
  addOrderApiV1TenantsTenantIdOrdersPost,
  allocateOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdAllocatePost,
  createOrderShipmentLabelApiV1TenantsTenantIdOrdersOrderIdShipmentsLabelPost,
  deliverOrderApiV1TenantsTenantIdOrdersOrderIdDeliverPost,
  getOrderDeliveryApiV1TenantsTenantIdOrdersOrderIdDeliveryGet,
  getOrderShipmentHistoryApiV1TenantsTenantIdOrdersShipmentsShipmentIdHistoryGet,
  listOrderShipmentsApiV1TenantsTenantIdOrdersOrderIdShipmentsGet,
  listOrderStockApiV1TenantsTenantIdOrdersOrderIdStockGet,
  planOrderDeliveryApiV1TenantsTenantIdOrdersOrderIdDeliveryPut,
  rateOrderShipmentApiV1TenantsTenantIdOrdersOrderIdShipmentsRatesPost,
  recordOrderDeliveryProofApiV1TenantsTenantIdOrdersOrderIdDeliveryProofPost,
  refreshOrderShipmentApiV1TenantsTenantIdOrdersShipmentsShipmentIdRefreshPost,
  releaseOrderStockApiV1TenantsTenantIdOrdersOrderIdStockReleasePost,
  sendOrderToPartnerApiV1TenantsTenantIdOrdersOrderIdShipmentsPartnerPost,
  voidOrderShipmentApiV1TenantsTenantIdOrdersShipmentsShipmentIdVoidPost,
  cancelOrderShipmentAtPartnerApiV1TenantsTenantIdOrdersShipmentsShipmentIdCancelPost,
  getOrderShippingDefaultsApiV1TenantsTenantIdOrdersOrderIdShippingDefaultsGet,
  listOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsGet,
  removeOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsDelete,
  saveOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsPut,
  type OrderShippingDefaultsModel,
  type OrderDeliveryModel,
  type OrderPackageModel,
  type OrderRateModel,
  type OrderShipmentModel,
  type OrderShipmentMoveModel,
  type OrderShipToModel,
  type OrderStockHoldModel,
  addOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsPost,
  addOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPost,
  changeOrderApiV1TenantsTenantIdOrdersOrderIdPut,
  changeOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdPut,
  getOrderApiV1TenantsTenantIdOrdersOrderIdGet,
  getOrderCheckSettingsApiV1TenantsTenantIdOrdersCheckSettingsGet,
  getOrderHistoryApiV1TenantsTenantIdOrdersOrderIdHistoryGet,
  getOrderMedicalApiV1TenantsTenantIdOrdersOrderIdMedicalGet,
  getOrderPaperHistoryApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdHistoryGet,
  getOrderPaperMedicalApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdMedicalGet,
  getOrderPaperworkSettingsApiV1TenantsTenantIdOrdersPaperworkSettingsGet,
  listExpiringOrderPaperworkApiV1TenantsTenantIdOrdersPaperworkExpiringGet,
  listOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkGet,
  listOrdersApiV1TenantsTenantIdOrdersGet,
  listRequiredOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkRequiredGet,
  moveOrderStatusApiV1TenantsTenantIdOrdersOrderIdStatusPost,
  putOrderMedicalApiV1TenantsTenantIdOrdersOrderIdMedicalPut,
  putOrderPaperMedicalApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdMedicalPut,
  receiveOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdReceivePost,
  recertifyOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRecertifyPost,
  rejectOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRejectPost,
  removeOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdDelete,
  requestOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRequestPost,
  runOrderChecksApiV1TenantsTenantIdOrdersOrderIdChecksGet,
  saveOrderCheckSettingsApiV1TenantsTenantIdOrdersCheckSettingsStatusPut,
  saveOrderPaperworkSettingsApiV1TenantsTenantIdOrdersPaperworkSettingsPut,
  signOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdSignPost,
  syncOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkSyncPost,
  type CheckOutcomeModel,
  type CheckSettingModel,
  type CheckSettingsResponse,
  type MedicalBody,
  type MedicalModel,
  type OrderAddBody,
  type OrderBody,
  type OrderItemBody,
  type OrderPaperMedicalModel,
  type OrderPaperModel,
  type OrderPaperMoveModel,
  type OrderPaperNeedModel,
  type OrderPaperSignBody,
  type OrderPaperworkSettingsBody,
  type OrderPaperworkSettingsModel,
  type StatusMoveModel,
  type StatusMovedResponse,
  type StoredOrderItemModel,
  type StoredOrderModel,
} from "@connect/api-contracts";
import {
  assignOrderApiV1TenantsTenantIdOrdersOrderIdAssigneePut,
  bulkAssignOrdersApiV1TenantsTenantIdOrdersBulkAssignPost,
  bulkMoveOrderStatusApiV1TenantsTenantIdOrdersBulkStatusPost,
  chooseOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsurancePut,
  copyOrderApiV1TenantsTenantIdOrdersOrderIdCopyPost,
  decideOrderApprovalApiV1TenantsTenantIdOrdersOrderIdApprovalPost,
  getOrderFormTemplatesApiV1TenantsTenantIdOrdersFormTemplatesGet,
  getOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsuranceGet,
  getOrderTypeSettingsApiV1TenantsTenantIdOrdersTypeSettingsGet,
  listOrderFormsApiV1TenantsTenantIdOrdersOrderIdFormsGet,
  pickupOrderApiV1TenantsTenantIdOrdersOrderIdPickupPost,
  printOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsPost,
  removeOrderFormTemplateApiV1TenantsTenantIdOrdersFormTemplatesKindDelete,
  resetOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsuranceResetPost,
  saveOrderFormTemplateApiV1TenantsTenantIdOrdersFormTemplatesKindPut,
  saveOrderTypeSettingApiV1TenantsTenantIdOrdersTypeSettingsPut,
  signOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsFormIdSignPost,
  splitOrderApiV1TenantsTenantIdOrdersOrderIdSplitPost,
  voidOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsFormIdVoidPost,
  type OrderBulkResponse,
  type OrderCompletionModel,
  type OrderFormKindModel,
  type OrderFormModel,
  type OrderFormNeedModel,
  type OrderFormTemplateBody,
  type OrderFormTemplateModel,
  type OrderInsuranceResponse,
  type OrderPolicyOptionModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/**
 * The orders screens' calls to the `orders` module's routes, through the generated client.
 * The plain order never carries the medical part: that is read only when someone opens it,
 * through its own route and permission.
 */

export type Order = StoredOrderModel;
export type OrderItem = StoredOrderItemModel;
export type OrderInput = OrderBody;
export type NewOrder = OrderAddBody;
export type ItemInput = OrderItemBody;
export type StatusMove = StatusMoveModel;
export type CheckOutcome = CheckOutcomeModel;
export type Medical = MedicalModel;
export type Paper = OrderPaperModel;
export type PaperNeed = OrderPaperNeedModel;
export type PaperMove = OrderPaperMoveModel;
export type PaperMedical = OrderPaperMedicalModel;
export type PaperworkSettings = OrderPaperworkSettingsModel;
export type CheckSettings = CheckSettingsResponse;
export type CheckSetting = CheckSettingModel;

/** The four statuses an order has, with the words the orders module uses for them. A
 *  client's approved workflow may rename them; its stage labels are used when readable. */
export const STATUS_LABEL: Record<string, string> = {
  open: "Open",
  on_hold: "On hold",
  done: "Completed",
  cancelled: "Cancelled",
};
export const STATUSES = Object.keys(STATUS_LABEL);

export interface OrderSearch {
  status?: string;
  order_type?: string;
  contact_id?: string;
  branch_id?: string;
  number?: string;
  assignee_id?: string;
  unassigned?: boolean;
  approval?: string;
  purpose?: string;
  from_order_id?: string;
  owner_id?: string;
  /** Part of the ordering doctor's name, or their NPI. */
  prescriber?: string;
  /** The date needed (year-month-day) on or after, and on or before. */
  needed_from?: string;
  needed_to?: string;
  /** Orders that bill this payer. */
  payer_id?: string;
  limit?: number;
  offset?: number;
}

/** What an order is for. A pickup or exchange order is made from a completed order. */
export const PURPOSE_LABEL: Record<string, string> = { delivery: "Delivery", pickup: "Pickup", exchange: "Exchange" };
export const MADE_FROM_LABEL: Record<string, string> = { copy: "Copied from", split: "Split from", pickup: "Pickup of", exchange: "Exchange of" };
export const APPROVAL_LABEL: Record<string, string> = { pending: "Waits for approval", approved: "Approved", rejected: "Rejected" };

const see = <T>(what: string, call: () => Promise<T>) => guarded("orders.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("orders.change", what, call);

export const fetchOrders = (tenantId: string, search: OrderSearch = {}): Promise<Page<Order>> =>
  see("the orders", () => listOrdersApiV1TenantsTenantIdOrdersGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.orders,
    total: found.total,
  }));

export const fetchOrder = (tenantId: string, id: string) => see("this order", () => getOrderApiV1TenantsTenantIdOrdersOrderIdGet(tenantId, id));

export const addOrder = (tenantId: string, order: NewOrder) => change("adding orders", () => addOrderApiV1TenantsTenantIdOrdersPost(tenantId, order));

export const saveOrder = (tenantId: string, id: string, order: OrderInput) =>
  change("changing orders", () => changeOrderApiV1TenantsTenantIdOrdersOrderIdPut(tenantId, id, order));

export const addItem = (tenantId: string, id: string, item: ItemInput) =>
  change("adding items", () => addOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsPost(tenantId, id, item));

export const saveItem = (tenantId: string, id: string, itemId: string, item: ItemInput) =>
  change("changing items", () => changeOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdPut(tenantId, id, itemId, item));

export const removeItem = (tenantId: string, id: string, itemId: string) =>
  change("removing items", () => removeOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdDelete(tenantId, id, itemId));

/** Moves the status. The workflow decides whether the move is allowed and runs the checks
 *  it names; an error check blocks it. */
export const moveStatus = (tenantId: string, id: string, to: string, reason: string): Promise<StatusMovedResponse> =>
  change("moving an order's status", () => moveOrderStatusApiV1TenantsTenantIdOrdersOrderIdStatusPost(tenantId, id, reason ? { to, reason } : { to }));

export const fetchHistory = (tenantId: string, id: string) =>
  see("the status history", () => getOrderHistoryApiV1TenantsTenantIdOrdersOrderIdHistoryGet(tenantId, id)).then((found) => found.moves);

/** Runs every check now, for a move to `status` when one is named. Saves nothing. */
export const runChecks = (tenantId: string, id: string, status = "") =>
  see("the order checks", () => runOrderChecksApiV1TenantsTenantIdOrdersOrderIdChecksGet(tenantId, id, status ? { status } : undefined));

export const fetchMedical = (tenantId: string, id: string) =>
  guarded("orders.medical.see", "the order's medical part", () => getOrderMedicalApiV1TenantsTenantIdOrdersOrderIdMedicalGet(tenantId, id));

export const saveMedical = (tenantId: string, id: string, medical: MedicalBody) =>
  guarded("orders.medical.change", "changing the order's medical part", () =>
    putOrderMedicalApiV1TenantsTenantIdOrdersOrderIdMedicalPut(tenantId, id, medical),
  );

export const fetchCheckSettings = (tenantId: string) =>
  see("the check settings", () => getOrderCheckSettingsApiV1TenantsTenantIdOrdersCheckSettingsGet(tenantId));

export const saveCheckSettings = (tenantId: string, status: string, orderType: string, checks: CheckSetting[]) =>
  change("changing the check settings", () =>
    saveOrderCheckSettingsApiV1TenantsTenantIdOrdersCheckSettingsStatusPut(tenantId, status, { order_type: orderType, checks }),
  );

/* ---------- paperwork ---------- */

export const fetchPapers = (tenantId: string, id: string) =>
  see("the paperwork", () => listOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkGet(tenantId, id)).then((found) => found.papers);

export const fetchNeeds = (tenantId: string, id: string) =>
  see("the paperwork the order needs", () => listRequiredOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkRequiredGet(tenantId, id)).then(
    (found) => found.needs,
  );

export const addPaper = (tenantId: string, id: string, kind: string, itemId: string | null, purpose: string) =>
  change("adding paperwork", () =>
    addOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPost(tenantId, id, { kind, item_id: itemId, ...(purpose ? { purpose } : {}) }),
  );

/** Adds a row for each paper the order needs and has none of. */
export const syncPapers = (tenantId: string, id: string) =>
  change("adding the missing paperwork", () => syncOrderPaperworkApiV1TenantsTenantIdOrdersOrderIdPaperworkSyncPost(tenantId, id)).then(
    (found) => found.papers,
  );

export const requestPaper = (tenantId: string, id: string, paperId: string, how: string, from: string | null) =>
  change("asking for paperwork", () =>
    requestOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRequestPost(tenantId, id, paperId, { how, requested_from: from }),
  );

export const receivePaper = (tenantId: string, id: string, paperId: string, documentId: string) =>
  change("receiving paperwork", () =>
    receiveOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdReceivePost(tenantId, id, paperId, { document_id: documentId }),
  );

export const signPaper = (tenantId: string, id: string, paperId: string, sign: OrderPaperSignBody) =>
  change("signing paperwork", () => signOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdSignPost(tenantId, id, paperId, sign));

export const rejectPaper = (tenantId: string, id: string, paperId: string, reason: string) =>
  change("rejecting paperwork", () =>
    rejectOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRejectPost(tenantId, id, paperId, { reason }),
  );

export const recertifyPaper = (tenantId: string, id: string, paperId: string) =>
  change("recertifying paperwork", () => recertifyOrderPaperApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdRecertifyPost(tenantId, id, paperId));

export const fetchPaperHistory = (tenantId: string, id: string, paperId: string) =>
  see("the paper's history", () => getOrderPaperHistoryApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdHistoryGet(tenantId, id, paperId)).then(
    (found) => found.moves,
  );

/** What a paper says (diagnoses and answers). Sealed; loaded only when opened. */
export const fetchPaperMedical = (tenantId: string, id: string, paperId: string) =>
  guarded("orders.medical.see", "what the paper says", () =>
    getOrderPaperMedicalApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdMedicalGet(tenantId, id, paperId),
  );

export const savePaperMedical = (tenantId: string, id: string, paperId: string, medical: PaperMedical) =>
  guarded("orders.medical.change", "changing what the paper says", () =>
    putOrderPaperMedicalApiV1TenantsTenantIdOrdersOrderIdPaperworkPaperIdMedicalPut(tenantId, id, paperId, medical),
  );

export const fetchExpiring = (tenantId: string, search: { within?: number; limit?: number; offset?: number }): Promise<Page<Paper>> =>
  see("the expiring paperwork", () => listExpiringOrderPaperworkApiV1TenantsTenantIdOrdersPaperworkExpiringGet(tenantId, only({ ...search }))).then(
    (found) => ({ rows: found.papers, total: found.total }),
  );

export const fetchPaperworkSettings = (tenantId: string) =>
  see("the paperwork settings", () => getOrderPaperworkSettingsApiV1TenantsTenantIdOrdersPaperworkSettingsGet(tenantId));

export const savePaperworkSettings = (tenantId: string, settings: OrderPaperworkSettingsBody) =>
  change("changing the paperwork settings", () => saveOrderPaperworkSettingsApiV1TenantsTenantIdOrdersPaperworkSettingsPut(tenantId, settings));

/** The fields a person edits, from a saved order. */
export function inputOf(order: Order): OrderInput {
  return {
    contact_id: order.contact_id,
    order_type: order.order_type,
    branch_id: order.branch_id,
    order_date: order.order_date,
    needed_date: order.needed_date,
    self_pay: order.self_pay,
    prescriber_name: order.prescriber_name,
    prescriber_npi: order.prescriber_npi,
    referring_name: order.referring_name,
    referring_npi: order.referring_npi,
    pcp_name: order.pcp_name,
    pcp_npi: order.pcp_npi,
    external_id: order.external_id,
  };
}

export function itemInputOf(item: OrderItem): ItemInput {
  return {
    code: item.code,
    quantity: item.quantity,
    charge_cents: item.charge_cents,
    authorization_required: item.authorization_required,
    price_type: item.price_type,
    modifiers: item.modifiers,
  };
}

/* ---------- stock, delivery and shipments ---------- */

export type StockHold = OrderStockHoldModel;
export type Delivery = OrderDeliveryModel;
export type Shipment = OrderShipmentModel;
export type ShipTo = OrderShipToModel;
export type Package = OrderPackageModel;
export type Rate = OrderRateModel;
export type ShipmentMove = OrderShipmentMoveModel;
export type DeliveryMethod = "courier" | "shipment" | "pickup" | "other";

export const DELIVERY_METHOD: Record<DeliveryMethod, string> = { courier: "Our own delivery", shipment: "Shipped by a carrier", pickup: "Picked up", other: "Other" };
export const SHIPMENT_STATUS: Record<string, string> = {
  label_created: "Label created",
  sent_to_partner: "Sent to the partner",
  in_transit: "In transit",
  out_for_delivery: "Out for delivery",
  delivered: "Delivered",
  exception: "Needs attention",
  returned: "Returned",
  voided: "Voided",
  cancelled: "Cancelled",
};

/** What is held for the order's items, consumed or released. */
export const fetchStockHolds = (tenantId: string, id: string) =>
  see("the stock held for the order", () => listOrderStockApiV1TenantsTenantIdOrdersOrderIdStockGet(tenantId, id)).then((found) => found.holds);

export const allocate = (tenantId: string, id: string, itemId: string, hold: { inventory_item_id: string; quantity?: number | null; location_id?: string | null; serial?: string }) =>
  change("holding stock for orders", () => allocateOrderItemApiV1TenantsTenantIdOrdersOrderIdItemsItemIdAllocatePost(tenantId, id, itemId, hold));

/** Gives back what is held, for one item or (with none named) all of them. */
export const release = (tenantId: string, id: string, itemId: string | null) =>
  change("giving back held stock", () => releaseOrderStockApiV1TenantsTenantIdOrdersOrderIdStockReleasePost(tenantId, id, { order_item_id: itemId }));

export const fetchDelivery = (tenantId: string, id: string) =>
  see("the order's delivery", () => getOrderDeliveryApiV1TenantsTenantIdOrdersOrderIdDeliveryGet(tenantId, id)).then((found) => found.delivery);

export const planDelivery = (tenantId: string, id: string, plan: { method: DeliveryMethod; appointment_id?: string | null; shipment_id?: string | null; note?: string }) =>
  change("planning deliveries", () => planOrderDeliveryApiV1TenantsTenantIdOrdersOrderIdDeliveryPut(tenantId, id, plan));

/** The order reached its contact: what is held is consumed, once. */
export const deliver = (tenantId: string, id: string, method: DeliveryMethod | null, note: string) =>
  change("recording deliveries", () => deliverOrderApiV1TenantsTenantIdOrdersOrderIdDeliverPost(tenantId, id, { method, note }));

export const recordProof = (tenantId: string, id: string, documentId: string, note: string) =>
  change("recording proof of delivery", () => recordOrderDeliveryProofApiV1TenantsTenantIdOrdersOrderIdDeliveryProofPost(tenantId, id, { document_id: documentId, note }));

export const fetchShipments = (tenantId: string, id: string) =>
  see("the order's shipments", () => listOrderShipmentsApiV1TenantsTenantIdOrdersOrderIdShipmentsGet(tenantId, id)).then((found) => found.shipments);

export type Direction = "outbound" | "inbound";
export type Signature = "none" | "required" | "adult";
export const DIRECTION: Record<string, string> = { outbound: "To the contact", inbound: "Return" };
export const SIGNATURE: Record<Signature, string> = { none: "No signature", required: "Signature required", adult: "Adult signature" };
export type ShippingDefaults = OrderShippingDefaultsModel;
/** Where a label goes, beyond the address: out to the contact or a return label back, from which of the client's branches. */
export interface LabelOptions {
  direction?: Direction;
  ship_from_branch_id?: string | null;
}

/** The carrier's rates, cheapest first. */
export const fetchRates = (tenantId: string, id: string, shipTo: ShipTo, packages: Package[], options: LabelOptions = {}) =>
  see("the shipping rates", () => rateOrderShipmentApiV1TenantsTenantIdOrdersOrderIdShipmentsRatesPost(tenantId, id, { ship_to: shipTo, packages, ...options })).then((found) => found.rates);

/** Buys a label (or a return label); it is kept as a document of the order. */
export const buyLabel = (tenantId: string, id: string, shipTo: ShipTo, packages: Package[], carrier: string, service: string, options: LabelOptions & { signature?: Signature } = {}) =>
  guarded("orders.shipments.change", "buying shipping labels", () =>
    createOrderShipmentLabelApiV1TenantsTenantIdOrdersOrderIdShipmentsLabelPost(tenantId, id, { ship_to: shipTo, packages, carrier, service, ...options }),
  );

/** Asks the fulfilment partner to cancel; `cancelled` false carries the partner's refusal. */
export const cancelAtPartner = (tenantId: string, shipmentId: string, reason: string) =>
  guarded("orders.shipments.change", "cancelling orders at the fulfilment partner", () =>
    cancelOrderShipmentAtPartnerApiV1TenantsTenantIdOrdersShipmentsShipmentIdCancelPost(tenantId, shipmentId, { reason }),
  );

/** What a new label of this order starts with (its type's defaults, else every type's), or null. */
export const fetchOrderShippingDefaults = async (tenantId: string, id: string): Promise<ShippingDefaults | null> => {
  try {
    return (await getOrderShippingDefaultsApiV1TenantsTenantIdOrdersOrderIdShippingDefaultsGet(tenantId, id)).defaults ?? null;
  } catch {
    return null;
  }
};

export const fetchShippingDefaults = (tenantId: string) =>
  see("the shipping defaults", () => listOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsGet(tenantId)).then((found) => found.defaults);

export const saveShippingDefaults = (tenantId: string, defaults: ShippingDefaults) =>
  change("the shipping defaults", () => saveOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsPut(tenantId, defaults));

export const removeShippingDefaults = (tenantId: string, orderType: string) =>
  change("the shipping defaults", () => removeOrderShippingDefaultsApiV1TenantsTenantIdOrdersShippingDefaultsDelete(tenantId, { order_type: orderType }));

export const sendToPartner = (tenantId: string, id: string, shipTo: ShipTo) =>
  guarded("orders.shipments.change", "sending orders to the fulfilment partner", () => sendOrderToPartnerApiV1TenantsTenantIdOrdersOrderIdShipmentsPartnerPost(tenantId, id, { ship_to: shipTo }));

export const fetchShipmentHistory = (tenantId: string, shipmentId: string) =>
  see("the shipment's history", () => getOrderShipmentHistoryApiV1TenantsTenantIdOrdersShipmentsShipmentIdHistoryGet(tenantId, shipmentId)).then((found) => found.moves);

export const voidShipment = (tenantId: string, shipmentId: string) =>
  guarded("orders.shipments.change", "voiding shipping labels", () => voidOrderShipmentApiV1TenantsTenantIdOrdersShipmentsShipmentIdVoidPost(tenantId, shipmentId));

/** Asks the carrier where the parcel is now. */
export const refreshShipment = (tenantId: string, shipmentId: string) =>
  guarded("orders.shipments.change", "tracking shipments", () => refreshOrderShipmentApiV1TenantsTenantIdOrdersShipmentsShipmentIdRefreshPost(tenantId, shipmentId));

/* ---------- order forms ---------- */

export type OrderFormKind = OrderFormKindModel;
export type OrderFormTemplate = OrderFormTemplateModel;
export type OrderFormTemplateInput = OrderFormTemplateBody;
export type PrintedForm = OrderFormModel;
export type FormNeed = OrderFormNeedModel;

export const FORM_STATUS: Record<string, string> = { printed: "Printed, not signed", signed: "Signed", void: "Void" };

export const fetchFormTemplates = (tenantId: string) =>
  see("the order form wording", () => getOrderFormTemplatesApiV1TenantsTenantIdOrdersFormTemplatesGet(tenantId));

export const saveFormTemplate = (tenantId: string, kind: string, template: OrderFormTemplateInput) =>
  change("changing the order form wording", () => saveOrderFormTemplateApiV1TenantsTenantIdOrdersFormTemplatesKindPut(tenantId, kind, template));

/** The order type goes back to the wording for every type, else the built-in wording. */
export const removeFormTemplate = (tenantId: string, kind: string, orderType: string) =>
  change("changing the order form wording", () =>
    removeOrderFormTemplateApiV1TenantsTenantIdOrdersFormTemplatesKindDelete(tenantId, kind, orderType ? { order_type: orderType } : undefined),
  );

/** Each kind of form that fits the order, with the forms printed of it. */
export const fetchFormNeeds = (tenantId: string, id: string) =>
  see("the order's forms", () => listOrderFormsApiV1TenantsTenantIdOrdersOrderIdFormsGet(tenantId, id)).then((found) => found.needs);

/** Prints a form from the order as it is now; the PDF is filed as a document of the order. */
export const printForm = (tenantId: string, id: string, kind: string) =>
  change("printing order forms", () => printOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsPost(tenantId, id, { kind }));

export const signForm = (tenantId: string, id: string, formId: string, sign: { name: string; relation: string; drawing: string }) =>
  change("signing order forms", () => signOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsFormIdSignPost(tenantId, id, formId, sign));

export const voidForm = (tenantId: string, id: string, formId: string, reason: string) =>
  change("voiding order forms", () => voidOrderFormApiV1TenantsTenantIdOrdersOrderIdFormsFormIdVoidPost(tenantId, id, formId, { reason }));

/* ---------- insurance ---------- */

export type OrderInsurance = OrderInsuranceResponse;
export type PolicyOption = OrderPolicyOptionModel;
export type Completion = OrderCompletionModel;

export const fetchInsurance = (tenantId: string, id: string) =>
  see("the order's insurance", () => getOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsuranceGet(tenantId, id));

/** Primary first; a rank left empty ends the list. */
export const chooseInsurance = (tenantId: string, id: string, policyIds: string[]) =>
  change("choosing the order's insurance", () => chooseOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsurancePut(tenantId, id, { policy_ids: policyIds }));

export const resetInsurance = (tenantId: string, id: string) =>
  change("choosing the order's insurance", () => resetOrderInsuranceApiV1TenantsTenantIdOrdersOrderIdInsuranceResetPost(tenantId, id));

/* ---------- actions on whole orders ---------- */

export type BulkOutcome = OrderBulkResponse;

export const copyOrder = (tenantId: string, id: string, copy: { status: string; with_items: boolean; reason: string }) =>
  change("copying orders", () => copyOrderApiV1TenantsTenantIdOrdersOrderIdCopyPost(tenantId, id, copy));

export const splitOrder = (tenantId: string, id: string, itemIds: string[]) =>
  change("splitting orders", () => splitOrderApiV1TenantsTenantIdOrdersOrderIdSplitPost(tenantId, id, { item_ids: itemIds }));

export const pickupOrder = (tenantId: string, id: string, kind: "pickup" | "exchange", itemIds: string[], reason: string) =>
  change("making pickup and exchange orders", () => pickupOrderApiV1TenantsTenantIdOrdersOrderIdPickupPost(tenantId, id, { kind, item_ids: itemIds, reason }));

export const assignOrder = (tenantId: string, id: string, assigneeId: string | null) =>
  change("assigning orders", () => assignOrderApiV1TenantsTenantIdOrdersOrderIdAssigneePut(tenantId, id, { assignee_id: assigneeId }));

export const decideApproval = (tenantId: string, id: string, decision: "approve" | "reject", note: string) =>
  guarded("orders.approve", "approving orders", () => decideOrderApprovalApiV1TenantsTenantIdOrdersOrderIdApprovalPost(tenantId, id, { decision, note }));

export const bulkMove = (tenantId: string, orderIds: string[], to: string, reason: string) =>
  change("moving orders' status", () => bulkMoveOrderStatusApiV1TenantsTenantIdOrdersBulkStatusPost(tenantId, { order_ids: orderIds, to, reason }));

export const bulkAssign = (tenantId: string, orderIds: string[], assigneeId: string | null) =>
  change("assigning orders", () => bulkAssignOrdersApiV1TenantsTenantIdOrdersBulkAssignPost(tenantId, { order_ids: orderIds, assignee_id: assigneeId }));

/** The order types whose new orders wait for an approval before they are completed. */
export const fetchApprovalTypes = (tenantId: string) =>
  see("the order type settings", () => getOrderTypeSettingsApiV1TenantsTenantIdOrdersTypeSettingsGet(tenantId)).then((found) => found.approval_types);

export const saveApprovalType = (tenantId: string, orderType: string, required: boolean) =>
  change("changing the order type settings", () =>
    saveOrderTypeSettingApiV1TenantsTenantIdOrdersTypeSettingsPut(tenantId, { order_type: orderType, approval_required: required }),
  ).then((found) => found.approval_types);
