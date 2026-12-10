import { useQuery } from "@tanstack/react-query";

import { fetchPayers } from "../../../../features/coverage/api";
import { fetchPeople as fetchDoctors, fetchPlaces } from "../../../../features/directory/api";
import { fetchLocations } from "../../../../features/inventory/api";
import { fetchBranches, fetchStaffProfileChoices, type Choice } from "../../../../features/workspace/api";

export interface Option {
  value: string;
  label: string;
}

/** The choices a person's work profile picks from: branches, the fixed code lists, the
 *  directory's doctors and places, payers, warehouses and vehicles. A list that cannot be
 *  loaded is empty, so the rest of the page still works. */
export function useStaffProfileOptions(tenantId: string, { full }: { full: boolean }) {
  const base = ["classic", "admin", "staff-profile", tenantId];
  const branches = useQuery({ queryKey: [...base, "branches"], queryFn: () => fetchBranches(tenantId), retry: false });
  const choices = useQuery({ queryKey: [...base, "choices"], queryFn: () => fetchStaffProfileChoices(tenantId), retry: false });
  const locations = useQuery({ queryKey: [...base, "locations"], queryFn: () => fetchLocations(tenantId), retry: false });
  const doctors = useQuery({ queryKey: [...base, "doctors"], queryFn: () => fetchDoctors(tenantId, { limit: 200 }), retry: false, enabled: full });
  const places = useQuery({ queryKey: [...base, "places"], queryFn: () => fetchPlaces(tenantId, { limit: 200 }), retry: false, enabled: full });
  const payers = useQuery({ queryKey: [...base, "payers"], queryFn: () => fetchPayers(tenantId, { limit: 200 }), retry: false, enabled: full });
  const ofKind = (kind: string): Option[] =>
    (locations.data ?? []).filter((item) => item.kind === kind && item.active).map((item) => ({ value: item.id, label: item.name }));
  const codes = (list: Choice[] | undefined): Option[] => list ?? [];
  return {
    branches: (branches.data ?? []).filter((item) => item.active).map((item) => ({ value: item.id, label: item.name })),
    userTypes: codes(choices.data?.user_types),
    bookingTypes: codes(choices.data?.booking_types),
    teamTypes: codes(choices.data?.team_types),
    technicianTypes: codes(choices.data?.technician_types),
    skillSets: codes(choices.data?.skill_sets),
    orderGroupTypes: codes(choices.data?.order_group_types),
    physicians: (doctors.data?.rows ?? []).map((item) => ({ value: item.id, label: [item.last_name, item.first_name].filter(Boolean).join(", ") })),
    facilities: (places.data?.rows ?? []).map((item) => ({ value: item.id, label: item.name })),
    payers: (payers.data?.rows ?? []).map((item) => ({ value: item.payer_id, label: item.name })),
    warehouses: ofKind("warehouse"),
    vehicles: ofKind("vehicle"),
  };
}

/** Keeps a saved id that is no longer offered, so the select does not drop it. */
export function withSaved(options: Option[], saved: string | null | undefined): Option[] {
  return saved && !options.some((option) => option.value === saved) ? [...options, { value: saved, label: "(not in the list)" }] : options;
}
