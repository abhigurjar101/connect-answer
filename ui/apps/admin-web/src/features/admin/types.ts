/**
 * Shapes of a client organization's setup as the staff routes return them
 * (`/api/v1/admin/tenants/{id}`). Kept here so admin-web does not import main-web.
 */
import type { PostalAddress } from "@connect/utilities";

export type Address = PostalAddress;

export interface Section {
  key: string;
  title: string;
  description: string;
  status: "completed" | "pending" | "skipped" | "coming_soon";
  required: boolean;
  skippable: boolean;
}

export interface Profile {
  legal_name: string;
  tax_id: string;
  npi: string;
  address: Address;
  go_live_date: string | null;
  complete: boolean;
  /** False for a business outside healthcare, which is not asked for a Tax ID or NPI. */
  medical: boolean;
}

export interface Branch {
  id: string;
  name: string;
  address: Address;
  phone: string;
  npi: string;
}

export interface Member {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  role_label: string;
  is_you: boolean;
}

export interface Invitation {
  id: string;
  email: string;
  role: string;
  role_label: string;
  state: "pending" | "expired" | "accepted" | "revoked";
}
