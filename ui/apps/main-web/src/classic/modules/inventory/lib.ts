import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchItems, fetchLocations, type Item, type Location } from "../../../features/inventory/api";
import { fetchVendorItems, fetchVendors, type Vendor, type VendorItem } from "../../../features/payables/api";
import { fetchResources, type Resource } from "../../../features/scheduling/api";
import { fetchBranches, fetchPeople, type Branch, type Member } from "../../../features/workspace/api";

/** Shared pieces of the classic Inventory screens: paths, words, number and date text, and
 *  the lookups (products, warehouses, vendors, people) every screen names things with. */

export const BASE = "/classic/inventory/inventoryDashboard";

export const PATHS = {
  dashboard: BASE,
  vendors: `${BASE}/vendor`,
  vendorAdd: `${BASE}/vendor/vendorAdd`,
  vendor: (id: string, tab?: string) => `${BASE}/vendor/vendorAdd/${id}${tab ? `?tab=${tab}` : ""}`,
  products: `${BASE}/product`,
  productAdd: `${BASE}/product/productAdd`,
  product: (id: string, tab?: string) => `${BASE}/product/${id}${tab ? `?tab=${tab}` : ""}`,
  purchaseOrders: `${BASE}/purchase-order`,
  purchaseOrderAdd: `${BASE}/purchase-order/add-purchase-order`,
  purchaseOrder: (id: string) => `${BASE}/purchase-order/add-purchase-order/${id}`,
  purchases: `${BASE}/purchases`,
  purchaseAdd: `${BASE}/purchases/addPurchase`,
  purchase: (id: string) => `${BASE}/purchases/addPurchase/${id}`,
  transfers: `${BASE}/transferInventory`,
  transferAdd: `${BASE}/transferInventory/addTransferInventory`,
  transfer: (id: string) => `${BASE}/transferInventory/addTransferInventory/${id}`,
  inventoryStatus: `${BASE}/inventoryStatus`,
  serialNoStatus: `${BASE}/searchSerialNoStatus`,
};

/** The old product statuses. The new API keeps only whether an item is in use. */
export const productStatus = (item: Pick<Item, "active">) => (item.active ? "Active" : "Inactive");

export const PO_STATUS_TEXT: Record<string, string> = {
  draft: "Open",
  approved: "Approved",
  sent: "Sent",
  partly_received: "Partially Received",
  received: "Completed",
  closed: "Completed",
  cancelled: "Cancelled",
};

/** The old Purchase Order tabs and the new statuses each holds. */
export const PO_TABS = {
  open: ["draft", "approved", "sent", "partly_received"],
  completed: ["received", "closed"],
  cancelled: ["cancelled"],
} as const;

export const TRANSFER_STATUS_TEXT: Record<string, string> = {
  requested: "Open",
  shipped: "In Transit",
  received: "Posted",
  cancelled: "Cancelled",
};

export const SERIAL_STATUS_TEXT: Record<string, string> = {
  in_stock: "In Stock",
  allocated: "Committed",
  in_transit: "In Transit",
  delivered: "Delivered",
  written_off: "Written Off",
};

/** "$1,234.50" from minor units. */
export function money(minor: number | null | undefined, currency = "USD"): string {
  if (minor === null || minor === undefined || !Number.isFinite(minor)) return "";
  try {
    return (minor / 100).toLocaleString("en-US", {
      style: "currency",
      currency: currency || "USD",
    });
  } catch {
    return `${currency} ${(minor / 100).toFixed(2)}`;
  }
}

/** Minor units from typed dollars ("12.5" is 1250); null when blank or not a number. */
export function toMinor(text: string): number | null {
  const clean = text.replace(/[$,\s]/g, "");
  if (!clean) return null;
  const value = Number(clean);
  return Number.isFinite(value) && value >= 0 ? Math.round(value * 100) : null;
}

/** Dollars for a form field from minor units. */
export const fromMinor = (minor: number | null | undefined): string => (minor === null || minor === undefined ? "" : (minor / 100).toFixed(2));

/** The old app's date: 12/03/2026. */
export function dateText(value: string | null | undefined): string {
  if (!value) return "";
  const day = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  if (Number.isNaN(day.getTime())) return value;
  return day.toLocaleDateString("en-US", {
    month: "2-digit",
    day: "2-digit",
    year: "numeric",
  });
}

export function dateTimeText(value: string | null | undefined): string {
  if (!value) return "";
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return value;
  return `${dateText(value)} ${at.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}`;
}

export const today = (): string => new Date().toISOString().slice(0, 10);

/** The short id the old grids showed as "Transaction Id". */
export const shortId = (id: string): string => id.slice(0, 8).toUpperCase();

/** Serial numbers typed one a line or separated by commas. */
export const serialsOf = (text: string): string[] => [
  ...new Set(
    text
      .split(/[\n,]/)
      .map((serial) => serial.trim())
      .filter(Boolean),
  ),
];

export interface Lookups {
  items: Item[];
  locations: Location[];
  vendors: Vendor[];
  vendorItems: VendorItem[];
  people: Member[];
  item: (id: string | null | undefined) => Item | undefined;
  itemName: (id: string | null | undefined) => string;
  location: (id: string | null | undefined) => string;
  vendor: (id: string | null | undefined) => Vendor | undefined;
  vendorName: (id: string | null | undefined) => string;
  /** The item's preferred vendor (else its first) from the vendors' catalogs. */
  vendorOfItem: (itemId: string | null | undefined) => Vendor | undefined;
  person: (id: string | null | undefined) => string;
  loading: boolean;
}

function quietly<T>(load: () => Promise<T>, fallback: T): () => Promise<T> {
  return async () => {
    try {
      return await load();
    } catch {
      return fallback;
    }
  };
}

/** Products (first 200), warehouses, vendors (first 200), catalogs and people, each
 *  loaded once and shared by every Inventory screen. A list the person may not read is
 *  empty; the screen then shows ids or nothing. */
export function useLookups(): Lookups {
  const { tenant } = useWorkspace();
  const options = { staleTime: 60_000, retry: false } as const;
  const items = useQuery({
    queryKey: ["classic-inventory", tenant.id, "items-lookup"],
    queryFn: quietly(() => fetchItems(tenant.id, { limit: 200, include_inactive: true }).then((page) => page.rows), [] as Item[]),
    ...options,
  });
  const locations = useQuery({
    queryKey: ["classic-inventory", tenant.id, "locations"],
    queryFn: quietly(() => fetchLocations(tenant.id, true), [] as Location[]),
    ...options,
  });
  const vendors = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendors-lookup"],
    queryFn: quietly(() => fetchVendors(tenant.id, { limit: 200 }).then((page) => page.rows), [] as Vendor[]),
    ...options,
  });
  const vendorItems = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-items"],
    queryFn: quietly(() => fetchVendorItems(tenant.id, {}), [] as VendorItem[]),
    ...options,
  });
  const people = useQuery({
    queryKey: ["classic-inventory", tenant.id, "people"],
    queryFn: quietly(() => fetchPeople(tenant.id).then((found) => found.members), [] as Member[]),
    ...options,
  });

  const itemList = items.data ?? [];
  const locationList = locations.data ?? [];
  const vendorList = vendors.data ?? [];
  const catalog = vendorItems.data ?? [];
  const peopleList = people.data ?? [];
  const vendor = (id: string | null | undefined) => (id ? vendorList.find((row) => row.id === id) : undefined);
  const item = (id: string | null | undefined) => (id ? itemList.find((row) => row.id === id) : undefined);
  return {
    items: itemList,
    locations: locationList,
    vendors: vendorList,
    vendorItems: catalog,
    people: peopleList,
    item,
    itemName: (id) => {
      const found = item(id);
      return found ? `${found.code} - ${found.name}` : "";
    },
    location: (id) => (id ? (locationList.find((row) => row.id === id)?.name ?? "") : ""),
    vendor,
    vendorName: (id) => vendor(id)?.name ?? "",
    vendorOfItem: (itemId) => {
      if (!itemId) return undefined;
      const sold = catalog.filter((row) => row.item_id === itemId);
      const chosen = sold.find((row) => row.preferred) ?? sold[0];
      return chosen ? vendor(chosen.vendor_id) : undefined;
    },
    person: (id) => {
      if (!id) return "";
      const found = peopleList.find((row) => row.user_id === id);
      return found ? found.full_name || found.email : "";
    },
    loading: items.isPending || locations.isPending,
  };
}

/** The choices for a warehouse dropdown: active locations. */
export const warehouseOptions = (lookups: Lookups) => lookups.locations.filter((row) => row.active).map((row) => ({ value: row.id, label: row.name }));

/** The choices for a product dropdown: active items. */
export const productOptions = (lookups: Lookups, only?: (item: Item) => boolean) =>
  lookups.items.filter((row) => row.active && (!only || only(row))).map((row) => ({ value: row.id, label: `${row.code} - ${row.name}` }));

/** The choices for an HCPCS dropdown: each billing code the active items carry. */
export const hcpcsOptions = (lookups: Lookups) =>
  [...new Set(lookups.items.filter((row) => row.active && row.billing_code).map((row) => row.billing_code))].sort().map((code) => ({ value: code, label: code }));

export const vendorOptions = (lookups: Lookups) => lookups.vendors.filter((row) => row.active).map((row) => ({ value: row.id, label: row.name }));

export interface Choice {
  value: string;
  label: string;
}

/** The active values of one of the client's lists (product group, transfer type, company
 *  type...), as dropdown choices. A list that cannot be read is empty. */
export function useListOptions(key: string): Choice[] {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic-inventory", tenant.id, "reference-lists"],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id)).lists;
      } catch {
        return [];
      }
    },
  });
  const list = (lists.data ?? []).find((row) => row.key === key);
  return (list?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
}

/** A saved code shown even when it is no longer an active choice. */
export const withCurrent = (choices: Choice[], value: string, label?: string): Choice[] =>
  !value || choices.some((row) => row.value === value) ? choices : [...choices, { value, label: label ?? value }];

export const labelOf = (choices: Choice[], value: string | null | undefined): string => (value ? (choices.find((row) => row.value === value)?.label ?? value) : "");

/** The organization's branches; empty when they cannot be read. */
export function useBranches(): Branch[] {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic-inventory", tenant.id, "branches"],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: quietly(() => fetchBranches(tenant.id), [] as Branch[]),
  });
  return branches.data ?? [];
}

/** The scheduling resources (drivers and vehicles) a transfer can be assigned to. */
export function useResources(): Resource[] {
  const { tenant } = useWorkspace();
  const resources = useQuery({
    queryKey: ["classic-inventory", tenant.id, "resources"],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: quietly(() => fetchResources(tenant.id, { limit: 200 }).then((page) => page.rows), [] as Resource[]),
  });
  return resources.data ?? [];
}
