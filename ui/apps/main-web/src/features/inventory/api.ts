import {
  addInventoryPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosPost,
  addInventoryServiceAreasApiV1TenantsTenantIdInventoryLocationsLocationIdServiceAreasPost,
  changeInventoryServiceAreaApiV1TenantsTenantIdInventoryServiceAreasAreaIdPut,
  findInventoryServingLocationApiV1TenantsTenantIdInventoryServiceAreasLookupGet,
  getInventoryDashboardApiV1TenantsTenantIdInventoryDashboardGet,
  getInventoryPhotoFileApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdFileGet,
  listInventoryPhotosApiV1TenantsTenantIdInventoryItemsItemIdPhotosGet,
  listInventoryServiceAreasApiV1TenantsTenantIdInventoryLocationsLocationIdServiceAreasGet,
  removeInventoryPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdRemovePost,
  removeInventoryServiceAreaApiV1TenantsTenantIdInventoryServiceAreasAreaIdDelete,
  setInventoryItemsActiveApiV1TenantsTenantIdInventoryItemsActivePost,
  setInventoryAssetNumbersApiV1TenantsTenantIdInventorySerialsAssetNumbersPut,
  listInventoryTopItemsApiV1TenantsTenantIdInventoryTopItemsGet,
  type InventoryItemDetailsModel,
  type InventoryItemActivityModel,
  setInventoryMainPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdMainPost,
  type InventoryDashboardResponse,
  type InventoryPhotoModel,
  type InventoryServiceAreaModel,
  type InventoryServiceAreaChangeBody,
  type InventoryServiceAreasBody,
  type InventoryLocationDetailsModel,
  type InventoryServingModel,
  addInventoryItemApiV1TenantsTenantIdInventoryItemsPost,
  addInventoryLocationApiV1TenantsTenantIdInventoryLocationsPost,
  adjustInventoryApiV1TenantsTenantIdInventoryAdjustPost,
  cancelInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdCancelPost,
  getInventoryItemFiguresApiV1TenantsTenantIdInventoryItemsItemIdFiguresGet,
  getInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdGet,
  listInventoryFiguresApiV1TenantsTenantIdInventoryFiguresGet,
  listInventoryItemHistoryApiV1TenantsTenantIdInventoryItemsItemIdHistoryGet,
  listInventoryLocationHistoryApiV1TenantsTenantIdInventoryLocationsLocationIdHistoryGet,
  listInventoryParLevelsApiV1TenantsTenantIdInventoryParLevelsGet,
  listInventoryRestockApiV1TenantsTenantIdInventoryRestockGet,
  listInventoryTransfersApiV1TenantsTenantIdInventoryTransfersGet,
  receiveInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdReceivePost,
  removeInventoryParLevelApiV1TenantsTenantIdInventoryParLevelsParIdDelete,
  requestInventoryTransferApiV1TenantsTenantIdInventoryTransfersPost,
  setInventoryParLevelApiV1TenantsTenantIdInventoryParLevelsPut,
  shipInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdShipPost,
  changeInventoryItemApiV1TenantsTenantIdInventoryItemsItemIdPut,
  changeInventoryLocationApiV1TenantsTenantIdInventoryLocationsLocationIdPut,
  countInventoryApiV1TenantsTenantIdInventoryCountsPost,
  getInventoryItemApiV1TenantsTenantIdInventoryItemsItemIdGet,
  getInventorySettingsApiV1TenantsTenantIdInventorySettingsGet,
  listInventoryItemsApiV1TenantsTenantIdInventoryItemsGet,
  listInventoryLocationsApiV1TenantsTenantIdInventoryLocationsGet,
  listInventoryLotsApiV1TenantsTenantIdInventoryItemsItemIdLotsGet,
  listInventoryMovementsApiV1TenantsTenantIdInventoryMovementsGet,
  listInventorySerialsApiV1TenantsTenantIdInventorySerialsGet,
  listInventoryStockApiV1TenantsTenantIdInventoryStockGet,
  receiveInventoryApiV1TenantsTenantIdInventoryReceivePost,
  returnInventoryApiV1TenantsTenantIdInventoryReturnPost,
  saveInventorySettingsApiV1TenantsTenantIdInventorySettingsPut,
  transferInventoryApiV1TenantsTenantIdInventoryTransferPost,
  writeOffInventoryApiV1TenantsTenantIdInventoryWriteOffPost,
  type InventoryAdjustBody,
  type InventoryArrivalBody,
  type InventoryChangeModel,
  type InventoryFiguresModel,
  type InventoryParLevelModel,
  type InventoryPlaceModel,
  type InventorySuggestionModel,
  type InventoryTransferLineBody,
  type InventoryTransferModel,
  type ListInventoryTransfersApiV1TenantsTenantIdInventoryTransfersGetParams,
  type InventoryCountBody,
  type InventoryItemBody,
  type InventoryItemChangeBody,
  type InventoryItemModel,
  type InventoryLocationBody,
  type InventoryLocationModel,
  type InventoryLotModel,
  type InventoryMovementModel,
  type InventoryReceiveBody,
  type InventoryReturnBody,
  type InventorySerialModel,
  type InventoryStockModel,
  type InventoryTransferBody,
  type InventoryWriteOffBody,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The inventory screens' calls: items, locations, stock, serial units, lots and the
 *  movements every change of stock writes. */

export type Item = InventoryItemModel;
export type ItemInput = InventoryItemBody;
export type ItemChange = InventoryItemChangeBody;
export type Location = InventoryLocationModel;
export type LocationInput = InventoryLocationBody;
export type Stock = InventoryStockModel;
export type Serial = InventorySerialModel;
export type Lot = InventoryLotModel;
export type Movement = InventoryMovementModel;
export type Figures = InventoryFiguresModel;
export type Change = InventoryChangeModel;
export type ParLevel = InventoryParLevelModel;
export type Place = Required<InventoryPlaceModel>;
export type Suggestion = InventorySuggestionModel;
export type Transfer = InventoryTransferModel;
export type TransferLineInput = InventoryTransferLineBody;
export type Arrival = InventoryArrivalBody;
export type Photo = InventoryPhotoModel;
export type ServiceArea = InventoryServiceAreaModel;
export type Serving = InventoryServingModel;
export type Dashboard = InventoryDashboardResponse;
export type ItemDetails = Required<InventoryItemDetailsModel>;
export type ItemActivity = InventoryItemActivityModel;

export const BLANK_DETAILS: ItemDetails = {
  product_group: "",
  product_category: "",
  reference_id: "",
  retail_price: null,
  billing_unit: "",
  billing_quantity: 1,
  calculate_billing: false,
  reorder_quantity: 0,
  associated_item_ids: [],
  maintenance_required: false,
  maintenance_frequency: "",
  description: "",
  video_url: "",
  video_description: "",
};

/** An item's details with every part filled in. */
export const detailsOf = (item: { details?: InventoryItemDetailsModel | null } | null | undefined): ItemDetails => ({
  ...BLANK_DETAILS,
  ...(item?.details ?? {}),
});

export const MAINTENANCE_FREQUENCY: Record<string, string> = {
  monthly: "Monthly",
  quarterly: "Quarterly",
  semiannual: "Every 6 Months",
  annual: "Yearly",
};

export const LOCATION_KIND: Record<string, string> = {
  warehouse: "Warehouse",
  vehicle: "Vehicle",
  shelf: "Shelf",
};
export const SERIAL_STATUS: Record<string, string> = {
  in_stock: "In stock",
  allocated: "Held",
  in_transit: "On a transfer",
  delivered: "Delivered",
  written_off: "Written off",
};
export const TRANSFER_STATUS: Record<string, string> = {
  requested: "Requested",
  shipped: "Shipped",
  received: "Received",
  cancelled: "Cancelled",
};
export const BLANK_PLACE: Place = {
  line1: "",
  line2: "",
  city: "",
  region: "",
  postal_code: "",
  contact_name: "",
  phone: "",
  email: "",
  fax: "",
};

/** A location's address on one line. */
export const placeText = (
  place: InventoryPlaceModel | null | undefined,
): string =>
  place
    ? [place.line1, place.line2, place.city, place.region, place.postal_code]
        .filter(Boolean)
        .join(", ")
    : "";

const see = <T>(what: string, call: () => Promise<T>) =>
  guarded("inventory.see", what, call);
const move = <T>(what: string, call: () => Promise<T>) =>
  guarded("inventory.change", what, call);
const adjust = <T>(what: string, call: () => Promise<T>) =>
  guarded("inventory.adjust", what, call);
const setup = <T>(what: string, call: () => Promise<T>) =>
  guarded("inventory.settings.change", what, call);

export const fetchItems = (
  tenantId: string,
  search: {
    search?: string;
    include_inactive?: boolean;
    limit?: number;
    offset?: number;
  } = {},
): Promise<Page<Item>> =>
  see("the items", () =>
    listInventoryItemsApiV1TenantsTenantIdInventoryItemsGet(
      tenantId,
      only({ ...search }),
    ),
  ).then((found) => ({ rows: found.items, total: found.total }));

export const fetchItem = (tenantId: string, id: string) =>
  see("this item", () =>
    getInventoryItemApiV1TenantsTenantIdInventoryItemsItemIdGet(tenantId, id),
  );

export const addItem = (tenantId: string, item: ItemInput) =>
  setup("adding items", () =>
    addInventoryItemApiV1TenantsTenantIdInventoryItemsPost(tenantId, item),
  );

export const saveItem = (tenantId: string, id: string, item: ItemChange) =>
  setup("changing items", () =>
    changeInventoryItemApiV1TenantsTenantIdInventoryItemsItemIdPut(
      tenantId,
      id,
      item,
    ),
  );

export const fetchLots = (tenantId: string, itemId: string) =>
  see("the item's lots", () =>
    listInventoryLotsApiV1TenantsTenantIdInventoryItemsItemIdLotsGet(
      tenantId,
      itemId,
    ),
  ).then((found) => found.lots);

export const fetchLocations = (tenantId: string, includeInactive = false) =>
  see("the locations", () =>
    listInventoryLocationsApiV1TenantsTenantIdInventoryLocationsGet(
      tenantId,
      includeInactive ? { include_inactive: true } : undefined,
    ),
  ).then((found) => found.locations);

export const addLocation = (tenantId: string, location: LocationInput) =>
  setup("adding locations", () =>
    addInventoryLocationApiV1TenantsTenantIdInventoryLocationsPost(
      tenantId,
      location,
    ),
  );

export const saveLocation = (
  tenantId: string,
  id: string,
  change: {
    name: string;
    branch_id?: string | null;
    active?: boolean;
    place?: Place | null;
    /** Left out keeps the saved details. */
    details?: InventoryLocationDetailsModel | null;
  },
) =>
  setup("changing locations", () =>
    changeInventoryLocationApiV1TenantsTenantIdInventoryLocationsLocationIdPut(
      tenantId,
      id,
      change,
    ),
  );

export const fetchStock = (
  tenantId: string,
  search: {
    item_id?: string;
    location_id?: string;
    limit?: number;
    offset?: number;
  },
): Promise<Page<Stock>> =>
  see("the stock", () =>
    listInventoryStockApiV1TenantsTenantIdInventoryStockGet(
      tenantId,
      only({ ...search }),
    ),
  ).then((found) => ({ rows: found.stock, total: found.total }));

export const fetchSerials = (
  tenantId: string,
  search: {
    item_id?: string;
    status?: string;
    location_id?: string;
    limit?: number;
    offset?: number;
  },
): Promise<Page<Serial>> =>
  see("the serial units", () =>
    listInventorySerialsApiV1TenantsTenantIdInventorySerialsGet(
      tenantId,
      only({ ...search }) as Parameters<
        typeof listInventorySerialsApiV1TenantsTenantIdInventorySerialsGet
      >[1],
    ),
  ).then((found) => ({ rows: found.serials, total: found.total }));

export const fetchMovements = (
  tenantId: string,
  search: {
    item_id?: string;
    location_id?: string;
    order_id?: string;
    kind?: string;
    limit?: number;
    offset?: number;
  },
): Promise<Page<Movement>> =>
  see("the movements", () =>
    listInventoryMovementsApiV1TenantsTenantIdInventoryMovementsGet(
      tenantId,
      only({ ...search }) as Parameters<
        typeof listInventoryMovementsApiV1TenantsTenantIdInventoryMovementsGet
      >[1],
    ),
  ).then((found) => ({
    rows: found.movements,
    total: found.total,
  }));

export const receive = (tenantId: string, body: InventoryReceiveBody) =>
  move("receiving stock", () =>
    receiveInventoryApiV1TenantsTenantIdInventoryReceivePost(tenantId, body),
  );
export const transfer = (tenantId: string, body: InventoryTransferBody) =>
  move("moving stock", () =>
    transferInventoryApiV1TenantsTenantIdInventoryTransferPost(tenantId, body),
  );
export const returnStock = (tenantId: string, body: InventoryReturnBody) =>
  move("returning stock", () =>
    returnInventoryApiV1TenantsTenantIdInventoryReturnPost(tenantId, body),
  );
export const adjustStock = (tenantId: string, body: InventoryAdjustBody) =>
  adjust("adjusting stock", () =>
    adjustInventoryApiV1TenantsTenantIdInventoryAdjustPost(tenantId, body),
  );
export const writeOff = (tenantId: string, body: InventoryWriteOffBody) =>
  adjust("writing off stock", () =>
    writeOffInventoryApiV1TenantsTenantIdInventoryWriteOffPost(tenantId, body),
  );
export const count = (tenantId: string, body: InventoryCountBody) =>
  adjust("counting stock", () =>
    countInventoryApiV1TenantsTenantIdInventoryCountsPost(tenantId, body),
  );

export const fetchSettings = (tenantId: string) =>
  see("the inventory settings", () =>
    getInventorySettingsApiV1TenantsTenantIdInventorySettingsGet(tenantId),
  );

export const saveSettings = (tenantId: string, expiryWarningDays: number) =>
  setup("changing the inventory settings", () =>
    saveInventorySettingsApiV1TenantsTenantIdInventorySettingsPut(tenantId, {
      expiry_warning_days: expiryWarningDays,
    }),
  );

/* ---------- figures, history, par levels, restock and transfers ---------- */

export const fetchFigures = (
  tenantId: string,
  search: {
    search?: string;
    include_inactive?: boolean;
    limit?: number;
    offset?: number;
  } = {},
): Promise<Page<Figures>> =>
  see("the figures", () =>
    listInventoryFiguresApiV1TenantsTenantIdInventoryFiguresGet(
      tenantId,
      only({ ...search }),
    ),
  ).then((found) => ({ rows: found.figures, total: found.total }));

export const fetchItemFigures = (tenantId: string, itemId: string) =>
  see("the item's figures", () =>
    getInventoryItemFiguresApiV1TenantsTenantIdInventoryItemsItemIdFiguresGet(
      tenantId,
      itemId,
    ),
  );

export const fetchItemHistory = (
  tenantId: string,
  itemId: string,
  page: { limit?: number; offset?: number } = {},
): Promise<Page<Change>> =>
  see("the item's history", () =>
    listInventoryItemHistoryApiV1TenantsTenantIdInventoryItemsItemIdHistoryGet(
      tenantId,
      itemId,
      only({ ...page }),
    ),
  ).then((found) => ({ rows: found.changes, total: found.total }));

export const fetchLocationHistory = (
  tenantId: string,
  locationId: string,
  page: { limit?: number; offset?: number } = {},
): Promise<Page<Change>> =>
  see("the location's history", () =>
    listInventoryLocationHistoryApiV1TenantsTenantIdInventoryLocationsLocationIdHistoryGet(
      tenantId,
      locationId,
      only({ ...page }),
    ),
  ).then((found) => ({ rows: found.changes, total: found.total }));

export const fetchParLevels = (
  tenantId: string,
  search: { item_id?: string; location_id?: string } = {},
) =>
  see("the par levels", () =>
    listInventoryParLevelsApiV1TenantsTenantIdInventoryParLevelsGet(
      tenantId,
      only({ ...search }),
    ),
  ).then((found) => found.par_levels);

export const setParLevel = (
  tenantId: string,
  body: {
    item_id: string;
    location_id: string;
    minimum: number;
    maximum: number;
  },
) =>
  setup("setting par levels", () =>
    setInventoryParLevelApiV1TenantsTenantIdInventoryParLevelsPut(
      tenantId,
      body,
    ),
  );

export const removeParLevel = (tenantId: string, id: string) =>
  setup("removing par levels", () =>
    removeInventoryParLevelApiV1TenantsTenantIdInventoryParLevelsParIdDelete(
      tenantId,
      id,
    ),
  );

export const fetchRestock = (tenantId: string, locationId?: string) =>
  see("the restock suggestions", () =>
    listInventoryRestockApiV1TenantsTenantIdInventoryRestockGet(
      tenantId,
      locationId ? { location_id: locationId } : undefined,
    ),
  ).then((found) => found.suggestions);

type TransferParams =
  ListInventoryTransfersApiV1TenantsTenantIdInventoryTransfersGetParams;

export const fetchTransfers = (
  tenantId: string,
  search: {
    status?: string;
    location_id?: string;
    item_id?: string;
    search?: string;
    limit?: number;
    offset?: number;
  } = {},
): Promise<Page<Transfer>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as TransferParams;
  if (status) params.status = [status] as TransferParams["status"];
  return see("the transfers", () =>
    listInventoryTransfersApiV1TenantsTenantIdInventoryTransfersGet(
      tenantId,
      params,
    ),
  ).then((found) => ({ rows: found.transfers, total: found.total }));
};

export const fetchTransfer = (tenantId: string, id: string) =>
  see("this transfer", () =>
    getInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdGet(
      tenantId,
      id,
    ),
  );

export const requestTransfer = (
  tenantId: string,
  body: {
    from_location_id: string;
    to_location_id: string;
    lines: TransferLineInput[];
    note?: string;
    kind?: string;
    assigned_to?: string | null;
    route_on?: string | null;
  },
) =>
  move("requesting transfers", () =>
    requestInventoryTransferApiV1TenantsTenantIdInventoryTransfersPost(
      tenantId,
      body,
    ),
  );

export const shipTransfer = (tenantId: string, id: string, tracking: string) =>
  move("shipping transfers", () =>
    shipInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdShipPost(
      tenantId,
      id,
      { tracking: tracking.trim() },
    ),
  );

export const receiveTransfer = (
  tenantId: string,
  id: string,
  arrived: Arrival[],
  reason: string,
) =>
  move("receiving transfers", () =>
    receiveInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdReceivePost(
      tenantId,
      id,
      { arrived, reason: reason.trim() },
    ),
  );

export const cancelTransfer = (tenantId: string, id: string, reason: string) =>
  move("cancelling transfers", () =>
    cancelInventoryTransferApiV1TenantsTenantIdInventoryTransfersTransferIdCancelPost(
      tenantId,
      id,
      { reason: reason.trim() },
    ),
  );

/** Serial numbers typed one a line or separated by commas. */
export function serialsOf(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((serial) => serial.trim())
    .filter(Boolean);
}

/** Switch many items on or off at once; each change is kept in its item's history. */
export const setItemsActive = (
  tenantId: string,
  itemIds: string[],
  active: boolean,
) =>
  setup("switching items on or off", () =>
    setInventoryItemsActiveApiV1TenantsTenantIdInventoryItemsActivePost(
      tenantId,
      { item_ids: itemIds, active },
    ),
  );

/** An item's photos, the main one first. */
export const fetchPhotos = (tenantId: string, itemId: string) =>
  see("the item's photos", () =>
    listInventoryPhotosApiV1TenantsTenantIdInventoryItemsItemIdPhotosGet(
      tenantId,
      itemId,
    ),
  ).then((found) => found.photos);

/** A PNG or JPEG of at most 8 MB, sent as base64. */
export const addPhoto = (
  tenantId: string,
  itemId: string,
  photo: { content_type: string; data: string; title?: string },
) =>
  setup("adding photos", () =>
    addInventoryPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosPost(
      tenantId,
      itemId,
      photo,
    ),
  );

/** One photo as a data URL an image can show. */
export const fetchPhotoUrl = (
  tenantId: string,
  itemId: string,
  documentId: string,
) =>
  see("the photo", () =>
    getInventoryPhotoFileApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdFileGet(
      tenantId,
      itemId,
      documentId,
    ),
  ).then((file) => `data:${file.content_type};base64,${file.data}`);

export const setMainPhoto = (
  tenantId: string,
  itemId: string,
  documentId: string,
) =>
  setup("choosing the main photo", () =>
    setInventoryMainPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdMainPost(
      tenantId,
      itemId,
      documentId,
    ),
  );

/** The photo is switched off, not deleted. */
export const removePhoto = (
  tenantId: string,
  itemId: string,
  documentId: string,
) =>
  setup("removing photos", () =>
    removeInventoryPhotoApiV1TenantsTenantIdInventoryItemsItemIdPhotosDocumentIdRemovePost(
      tenantId,
      itemId,
      documentId,
    ),
  );

/** The ZIP codes (and cities) a location serves. */
export const fetchServiceAreas = (tenantId: string, locationId: string) =>
  see("the location's service areas", () =>
    listInventoryServiceAreasApiV1TenantsTenantIdInventoryLocationsLocationIdServiceAreasGet(
      tenantId,
      locationId,
    ),
  ).then((found) => found.areas);

export const addServiceAreas = (
  tenantId: string,
  locationId: string,
  body: InventoryServiceAreasBody,
) =>
  setup("adding service areas", () =>
    addInventoryServiceAreasApiV1TenantsTenantIdInventoryLocationsLocationIdServiceAreasPost(
      tenantId,
      locationId,
      body,
    ),
  ).then((found) => found.areas);

export const saveServiceArea = (
  tenantId: string,
  areaId: string,
  body: InventoryServiceAreaChangeBody & { city: string; daily_limit: number | null },
) =>
  setup("changing service areas", () =>
    changeInventoryServiceAreaApiV1TenantsTenantIdInventoryServiceAreasAreaIdPut(
      tenantId,
      areaId,
      body,
    ),
  );

export const removeServiceArea = (tenantId: string, areaId: string) =>
  setup("removing service areas", () =>
    removeInventoryServiceAreaApiV1TenantsTenantIdInventoryServiceAreasAreaIdDelete(
      tenantId,
      areaId,
    ),
  );

/** The active locations that serve a ZIP code (and city), the best match first. */
export const findServing = (tenantId: string, zip: string, city = "") =>
  see("the service areas", () =>
    findInventoryServingLocationApiV1TenantsTenantIdInventoryServiceAreasLookupGet(
      tenantId,
      city.trim()
        ? { zip: zip.trim(), city: city.trim() }
        : { zip: zip.trim() },
    ),
  );

/** Give serial units of an item their asset numbers (blank clears one). */
export const saveAssetNumbers = (
  tenantId: string,
  itemId: string,
  numbers: { serial: string; asset_number: string }[],
) =>
  move("changing serial units", () =>
    setInventoryAssetNumbersApiV1TenantsTenantIdInventorySerialsAssetNumbersPut(
      tenantId,
      { item_id: itemId, numbers },
    ),
  ).then((found) => found.serials);

/** The items that moved most between two days: delivered (on rent), committed to orders,
 *  received, or any movement. */
export const fetchTopItems = (
  tenantId: string,
  measure: "delivered" | "committed" | "received" | "moved",
  start: string,
  end: string,
) =>
  see("the top products", () =>
    listInventoryTopItemsApiV1TenantsTenantIdInventoryTopItemsGet(tenantId, {
      measure,
      start,
      end,
      limit: 10,
    }),
  ).then((found) => found.items);

export const fetchDashboard = (tenantId: string) =>
  see("the inventory dashboard", () =>
    getInventoryDashboardApiV1TenantsTenantIdInventoryDashboardGet(tenantId),
  );

/** A file as base64, without its data URL prefix. */
export function fileBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(new Error("The file could not be read."));
    reader.readAsDataURL(file);
  });
}

/** "10001, 10002 10003" as five-digit ZIP codes. */
export function zipsOf(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\s,;]+/)
        .map((zip) => zip.trim())
        .filter(Boolean),
    ),
  ];
}
