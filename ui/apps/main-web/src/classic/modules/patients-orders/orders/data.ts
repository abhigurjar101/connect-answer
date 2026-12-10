import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type ReferenceList } from "@connect/api-contracts";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact } from "../../../../features/contacts/api";
import { fetchAccounts } from "../../../../features/crm/api";
import { fetchPeople as fetchDirectoryPeople, fetchPlaces } from "../../../../features/directory/api";
import { fetchLocations } from "../../../../features/inventory/api";
import { fetchOrder, STATUS_LABEL } from "../../../../features/orders/api";
import { fetchDetails } from "../../../../features/orders/deskApi";
import { fetchResources } from "../../../../features/scheduling/api";
import type { Option } from "../../../components";

/**
 * The data the order screens share: the order and its patient (one cache entry each, so
 * every tab sees a save at once), and the client's dropdown lists for order type, rental or
 * purchase and paperwork kind, read from the reference module with built-in fallbacks.
 */

export const ORDER_PATH = "/classic/dashboard/user/orders";
export const PATIENT_PATH = "/classic/dashboard/user/patientManagement";
export const PAR_PATH = "/classic/dashboard/user/pars";

export const orderKey = (tenantId: string, orderId: string) => ["classic", "po", "order", tenantId, orderId];

export function useOrder(orderId: string) {
  const { tenant } = useWorkspace();
  return useQuery({ queryKey: orderKey(tenant.id, orderId), retry: false, queryFn: () => fetchOrder(tenant.id, orderId) });
}

/** Refreshes the order and everything this module keyed under it. */
export function useRefreshOrder() {
  const client = useQueryClient();
  return () => void client.invalidateQueries({ queryKey: ["classic", "po"] });
}

export function usePatient(contactId: string | null | undefined) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "po", "contact", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchContact(tenant.id, contactId!),
  });
}

const FALLBACK: Record<string, Option[]> = {
  order_type: [
    { value: "UA", label: "Unassigned" },
    { value: "CP", label: "CPAP" },
    { value: "MI", label: "Miscellaneous" },
    { value: "HS", label: "HST" },
    { value: "RS", label: "Resupply" },
    { value: "NS", label: "New setup" },
    { value: "RCP", label: "Resupply CPAP" },
    { value: "EQ", label: "Equipment Pickup" },
    { value: "XCG", label: "Exchange" },
    { value: "PO", label: "Pickup Order" },
    { value: "RE", label: "Re-educate" },
    { value: "RP", label: "Replacement" },
    { value: "RC", label: "Recertification" },
  ],
  price_type: [
    { value: "P", label: "Purchase" },
    { value: "R", label: "Rental" },
  ],
  place_of_service: [
    { value: "12", label: "12 - Home" },
    { value: "11", label: "11 - Office" },
    { value: "13", label: "13 - Assisted living facility" },
    { value: "21", label: "21 - Inpatient hospital" },
    { value: "22", label: "22 - Outpatient hospital" },
    { value: "31", label: "31 - Skilled nursing facility" },
    { value: "32", label: "32 - Nursing facility" },
    { value: "33", label: "33 - Custodial care facility" },
    { value: "99", label: "99 - Other place of service" },
  ],
  paperwork_kind: [
    { value: "RX", label: "Prescription" },
    { value: "CMN", label: "Certificate of medical necessity" },
    { value: "DWO", label: "Written order" },
    { value: "F2F", label: "Face-to-face note" },
    { value: "DT", label: "Delivery ticket" },
    { value: "OTH", label: "Other" },
  ],
};

export function useOrderLists() {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "po", "reference-lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async (): Promise<ReferenceList[]> => {
      try {
        return (await getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id)).lists;
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => {
    const all = lists.data ?? [];
    const optionsOf = (key: string): Option[] => {
      const found = all.find((list) => list.key === key);
      const options = (found?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
      return options.length ? options : (FALLBACK[key] ?? []);
    };
    const labelOf = (key: string, code: string | null | undefined): string => {
      if (!code) return "";
      const found = all.find((list) => list.key === key)?.options.find((option) => option.code === code);
      return found?.label ?? FALLBACK[key]?.find((option) => option.value === code)?.label ?? code;
    };
    return { optionsOf, labelOf };
  }, [lists.data]);
}

export const statusLabel = (status: string) => STATUS_LABEL[status] ?? status;

export const STATUS_OPTIONS: Option[] = Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }));

/* ---------- working details and the lookups their dropdowns use ---------- */

export const detailsKey = (tenantId: string, orderId: string) => ["classic", "po", "order-details", tenantId, orderId];

/** The order's working details (Billing/Setup date, technician, STAT, instructions, VGM,
 *  the clinical doctor details, the DIF guide sheet) and each item's details. */
export function useOrderDetails(orderId: string) {
  const { tenant } = useWorkspace();
  return useQuery({ queryKey: detailsKey(tenant.id, orderId), retry: false, queryFn: () => fetchDetails(tenant.id, orderId) });
}

/** Options from a lookup the person may not be allowed to read: empty then, never an error. */
function useOptions(key: string, load: () => Promise<Option[]>) {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "po", "options", key, tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await load();
      } catch {
        return [] as Option[];
      }
    },
  });
  return useMemo(() => {
    const options = found.data ?? [];
    const names = new Map(options.map((option) => [option.value, option.label]));
    return { options, nameOf: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
  }, [found.data]);
}

/** The inventory locations an order is filled from. */
export function useWarehouses() {
  const { tenant } = useWorkspace();
  return useOptions("warehouses", async () => (await fetchLocations(tenant.id)).filter((location) => location.active).map((location) => ({ value: location.id, label: location.name })));
}

/** The referral sources: the CRM's accounts. */
export function useReferralSources() {
  const { tenant } = useWorkspace();
  return useOptions("referral-sources", async () => (await fetchAccounts(tenant.id, { limit: 200 })).rows.map((account) => ({ value: account.id, label: account.name })));
}

/** The directory's doctors and other professionals. */
export function useDoctors() {
  const { tenant } = useWorkspace();
  return useOptions("doctors", async () =>
    (await fetchDirectoryPeople(tenant.id, { limit: 200 })).rows.map((person) => ({
      value: person.id,
      label: `${person.last_name}, ${person.first_name}${person.npi ? ` (${person.npi})` : ""}`,
    })),
  );
}

/** The directory's facilities and other places. */
export function useFacilities() {
  const { tenant } = useWorkspace();
  return useOptions("facilities", async () => (await fetchPlaces(tenant.id, { limit: 200 })).rows.map((place) => ({ value: place.id, label: place.name })));
}

/** The scheduling resources (people, vehicles, rooms, teams). */
export function useResources() {
  const { tenant } = useWorkspace();
  return useOptions("resources", async () =>
    (await fetchResources(tenant.id, { limit: 200 })).rows.filter((resource) => resource.active).map((resource) => ({ value: resource.id, label: resource.name })),
  );
}

/** Yes or no, as the details keep it. */
export const YES_NO: Option[] = [
  { value: "Yes", label: "Yes" },
  { value: "No", label: "No" },
];
