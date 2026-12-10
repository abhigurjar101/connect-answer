import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type PatientExtrasModel } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchMakers } from "../../../../features/compliance/api";
import { fetchProfile, type PatientProfile, type PatientProfileInput } from "../../../../features/contacts/api";
import { addAlert, addClinical, fetchBranchNames, type AlertKind, type ClinicalEntry, type ClinicalKind } from "../../../../features/contacts/recordApi";
import { fetchPeople as fetchDirectoryPeople } from "../../../../features/directory/api";
import { ApiError } from "../../../../lib/api";
import type { Option } from "../../../components";

/**
 * What the old patient screens fill their extra dropdowns from, and the patient details
 * the new API keeps beside the medical part (`extra` of the patient profile): SSN, the id
 * in an earlier system, group, ordering doctor, technician, the compliance set-up, the
 * expected due date, the scheduling notes and the screening answers.
 */

export type PatientExtras = PatientExtrasModel;

export const NO_EXTRAS: PatientExtras = {
  ssn: "",
  legacy_ref: "",
  patient_group: "",
  ordering_doctor_id: null,
  technician_id: null,
  compliance_maker: "",
  compliance_type: "",
  compliance_setup_on: "",
  expected_due_date: "",
  scheduling_notes: "",
  screening: {},
};

/** The starting values of contacts' own lists, used until the client's lists load. */
const CONTACT_FALLBACK: Record<string, Option[]> = {
  patient_group: [
    { value: "SLP", label: "Sleep" },
    { value: "RES", label: "Respiratory" },
    { value: "DIA", label: "Diabetes" },
    { value: "MOB", label: "Mobility" },
    { value: "WND", label: "Wound care" },
    { value: "OTH", label: "Other" },
  ],
  compliance_type: [
    { value: "CPAP", label: "CPAP" },
    { value: "BIPAP", label: "BiPAP" },
    { value: "ASV", label: "ASV" },
    { value: "OXY", label: "Oxygen" },
    { value: "NIV", label: "Non-invasive ventilation" },
  ],
  allergy: [
    { value: "LATEX", label: "Latex" },
    { value: "PCN", label: "Penicillin" },
    { value: "SULFA", label: "Sulfa drugs" },
    { value: "ADH", label: "Adhesive tape" },
    { value: "NICKEL", label: "Nickel" },
    { value: "SIL", label: "Silicone" },
    { value: "NKA", label: "No known allergies" },
  ],
  disease: [
    { value: "OSA", label: "Obstructive sleep apnea" },
    { value: "COPD", label: "COPD" },
    { value: "CHF", label: "Congestive heart failure" },
    { value: "DM", label: "Diabetes" },
    { value: "HTN", label: "Hypertension" },
    { value: "AST", label: "Asthma" },
    { value: "OBS", label: "Obesity" },
  ],
};

/** The alerts a person may set from the old "Set Alert" dropdown. */
export const ALERT_OPTIONS: Option[] = [
  { value: "vip", label: "VIP" },
  { value: "insurance", label: "Insurance" },
  { value: "other", label: "Other" },
];

/** Contacts' own lists (patient group, compliance type, allergies, conditions). */
export function useContactLists() {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "po", "contact-lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id, { owner: "contacts" })).lists;
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => {
    const optionsOf = (key: string): Option[] => {
      const found = (lists.data ?? []).find((list) => list.key === key);
      const options = (found?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
      return options.length ? options : (CONTACT_FALLBACK[key] ?? []);
    };
    const labelOf = (key: string, code: string | null | undefined) => (code ? (optionsOf(key).find((option) => option.value === code)?.label ?? code) : "");
    return { optionsOf, labelOf };
  }, [lists.data]);
}

/** The patient profile, or null when the patient has none yet. A refusal stays an error. */
export function useProfile(contactId: string | undefined) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "po", "profile", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: async (): Promise<PatientProfile | null> => {
      try {
        return await fetchProfile(tenant.id, contactId!);
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 404) return null;
        throw caught;
      }
    },
  });
}

/** The fields of a saved profile as the save route takes them. */
export function profileInput(profile: PatientProfile | null | undefined): PatientProfileInput {
  return {
    weight_lbs: profile?.weight_lbs ?? null,
    height_ft: profile?.height_ft ?? null,
    height_in: profile?.height_in ?? null,
    death_date: profile?.death_date ?? "",
    race: profile?.race ?? "",
    ethnicity: profile?.ethnicity ?? "",
    notes: profile?.notes ?? "",
    extra: { ...NO_EXTRAS, ...(profile?.extra ?? {}) },
  };
}

/** "123-45-6789" from digits as typed. */
export function ssnText(value: string): string {
  const digits = value.replace(/\D/g, "").slice(0, 9);
  if (digits.length <= 3) return digits;
  if (digits.length <= 5) return `${digits.slice(0, 3)}-${digits.slice(3)}`;
  return `${digits.slice(0, 3)}-${digits.slice(3, 5)}-${digits.slice(5)}`;
}

export function ssnError(value: string): string {
  const digits = value.replace(/\D/g, "");
  return digits && digits.length !== 9 ? "SSN must be 9 digits." : "";
}

/** The directory's doctors, for Ordering Doctor. */
export function useDoctors() {
  const { tenant } = useWorkspace();
  const doctors = useQuery({
    queryKey: ["classic", "po", "doctors", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchDirectoryPeople(tenant.id, { limit: 200 })).rows;
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => {
    const rows = doctors.data ?? [];
    const options: Option[] = rows.filter((row) => row.active).map((row) => ({ value: row.id, label: row.label }));
    const names = new Map(rows.map((row) => [row.id, row.label]));
    return { options, nameOf: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
  }, [doctors.data]);
}

/** The makers' systems compliance knows, for Manufacturer. */
export function useMakers() {
  const { tenant } = useWorkspace();
  const makers = useQuery({
    queryKey: ["classic", "po", "makers", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchMakers(tenant.id);
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => (makers.data ?? []).map((maker) => ({ value: maker.name, label: maker.label })) as Option[], [makers.data]);
}

/** The branches the patient may be served from (contacts' own list of the organization's branches). */
export function useBranchOptions() {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic", "po", "contact-branches", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchBranchNames(tenant.id);
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => (branches.data ?? []).map((branch) => ({ value: branch.id, label: branch.name })) as Option[], [branches.data]);
}

/** Sets an alert of the chosen kind, unless one of that kind is already active. */
export async function setAlert(tenantId: string, contactId: string, kind: string, active: { kind: string; active: boolean }[] = []) {
  if (!kind || active.some((alert) => alert.kind === kind && alert.active)) return;
  await addAlert(tenantId, contactId, { kind: kind as AlertKind, text: "", active: true });
}

/** Adds an allergy or condition chosen from the list, unless it is already on file. */
export async function addListed(tenantId: string, contactId: string, kind: ClinicalKind, code: string, label: string, onFile: ClinicalEntry[] = []) {
  if (!code || onFile.some((entry) => entry.kind === kind && entry.active && (entry.code === code || entry.name === label))) return;
  await addClinical(tenantId, contactId, { kind, name: label, code: code.slice(0, 10), reaction: "", severity: "", onset: "", note: "", alert: false, active: true });
}
