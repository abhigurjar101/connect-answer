import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, type Contact, type ContactInput } from "../../../../features/contacts/api";
import type { Option } from "../../../components";
import { useLists } from "../shared/lookups";

/** Where the classic patient pages live. */
export const USER = "/classic/dashboard/user";
export const patientPath = (contactId: string) => `${USER}/patientManagement/${contactId}`;
export const orderPath = (orderId: string) => `${USER}/orders/${orderId}`;
export const newOrderPath = (contactId: string) => `${USER}/orders/new?contactId=${contactId}`;

/** Starting values for the patient lists, used until the client's own lists load. */
const FALLBACK: Record<string, Option[]> = {
  gender: [
    { value: "M", label: "Male" },
    { value: "F", label: "Female" },
    { value: "O", label: "Other" },
  ],
  title: [
    { value: "MR", label: "Mr." },
    { value: "MRS", label: "Mrs." },
    { value: "MS", label: "Ms." },
    { value: "DR", label: "Dr." },
  ],
  suffix: [
    { value: "JR", label: "Jr." },
    { value: "SR", label: "Sr." },
    { value: "II", label: "II" },
    { value: "III", label: "III" },
    { value: "IV", label: "IV" },
  ],
  marital_status: [
    { value: "S", label: "Single" },
    { value: "M", label: "Married" },
    { value: "D", label: "Divorced" },
    { value: "W", label: "Widowed" },
  ],
  language: [
    { value: "EN", label: "English" },
    { value: "ES", label: "Spanish" },
  ],
  contact_method: [
    { value: "phone", label: "Phone" },
    { value: "text", label: "Text" },
    { value: "email", label: "Email" },
  ],
  address_type: [
    { value: "P", label: "Primary Address" },
    { value: "B", label: "Billing Address" },
    { value: "D", label: "Delivery Address" },
    { value: "H", label: "Home Address" },
    { value: "E", label: "Emergency Address" },
  ],
  time_zone: [
    { value: "America/New_York", label: "Eastern" },
    { value: "America/Chicago", label: "Central" },
    { value: "America/Denver", label: "Mountain" },
    { value: "America/Los_Angeles", label: "Pacific" },
  ],
  contact_link_kind: [
    { value: "RP", label: "Responsible party" },
    { value: "EC", label: "Emergency contact" },
    { value: "GU", label: "Guardian" },
    { value: "OT", label: "Other" },
  ],
  insurance_level: [
    { value: "P", label: "Primary" },
    { value: "S", label: "Secondary" },
    { value: "T", label: "Tertiary" },
  ],
  relationship: [
    { value: "S", label: "Self" },
    { value: "SP", label: "Spouse" },
    { value: "C", label: "Child" },
    { value: "O", label: "Other" },
  ],
  race: [],
  ethnicity: [],
};

/** The client's lists with the patient fallbacks. */
export function usePatientLists() {
  const lists = useLists();
  return useMemo(() => {
    const optionsOf = (key: string): Option[] => {
      const found = lists.optionsOf(key);
      return found.length ? found : (FALLBACK[key] ?? []);
    };
    const labelOf = (key: string, code: string | null | undefined) => {
      if (!code) return "";
      const label = lists.labelOf(key, code);
      if (label && label !== code) return label;
      return FALLBACK[key]?.find((option) => option.value === code)?.label ?? code;
    };
    return { optionsOf, labelOf };
  }, [lists]);
}

export function useContact(contactId: string | undefined) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "po", "patient", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchContact(tenant.id, contactId!),
  });
}

export const LEVEL_LABEL: Record<string, string> = { P: "Primary", S: "Secondary", T: "Tertiary" };

/** The field problems the old patient forms showed under each field. */
export function patientErrors(form: ContactInput): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!form.first_name.trim()) errors.first_name = "First Name is required.";
  if (!form.last_name.trim()) errors.last_name = "Last Name is required.";
  if (!form.dob) errors.dob = "Date of Birth is required.";
  else if (form.dob > new Date().toISOString().slice(0, 10)) errors.dob = "Date of Birth can not be in the future.";
  if (form.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email)) errors.email = "Invalid Email Format.";
  for (const [key, label] of [
    ["mobile", "Mobile"],
    ["phone", "Home Phone"],
    ["work_phone", "Work Phone"],
  ] as const) {
    const digits = (form[key] ?? "").replace(/\D/g, "");
    if (digits && digits.length !== 10) errors[key] = `${label} must be 10 digits.`;
  }
  if (form.zip && !/^\d{5}(-\d{4})?$/.test(form.zip)) errors.zip = "Invalid Zip Code.";
  return errors;
}

/** Only digits, as the phone masks kept them. */
export const digits = (value: string) => value.replace(/\D/g, "").slice(0, 10);

export const contactAddress = (contact: Pick<Contact, "address" | "address2" | "city" | "state" | "zip">) =>
  [contact.address, contact.address2, [contact.city, contact.state].filter(Boolean).join(", "), contact.zip].filter(Boolean).join(" ");
