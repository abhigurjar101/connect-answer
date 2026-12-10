import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchVendors, type Bill, type Vendor } from "../../../features/payables/api";
import type { InvoiceDraft } from "../../../features/payables/invoiceApi";
import type { Option } from "../../components";

import "./payables.css";

/** Pieces the classic AP screens share. */

/** An uploaded invoice file on its way to the Invoice form: its waiting pages, what
 *  reading proposed (or why nothing was read), and the upload's facility and notes. */
export interface FromFile {
  fileId: string;
  name: string;
  pages: number[];
  vendorId: string;
  notes: string;
  draft: InvoiceDraft | null;
  readNote: string;
}

export const AP = "/classic/ap/apDashboard";

export function useTenantId(): string {
  return useWorkspace().tenant.id;
}

/** "$1,234.50" from minor units. */
export function money(minor: number | null | undefined, currency = "USD"): string {
  if (minor === null || minor === undefined) return "";
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(minor / 100);
  } catch {
    return (minor / 100).toFixed(2);
  }
}

/** Minor units from "1,234.50"; null when it is not an amount. */
export function minorFrom(text: string): number | null {
  const clean = text.replace(/[$,\s]/g, "");
  if (!clean || !/^-?\d+(\.\d{0,2})?$/.test(clean)) return null;
  return Math.round(Number(clean) * 100);
}

/** "12/03/2026". */
export function usDate(value: string | null | undefined): string {
  if (!value) return "";
  const [y, m, d] = value.slice(0, 10).split("-");
  return `${m}/${d}/${y}`;
}

export const today = () => new Date().toISOString().slice(0, 10);

/** The vendors ("Facility" in the old screens), for names and choices. */
export function useVendors() {
  const tenantId = useTenantId();
  const vendors = useQuery({
    queryKey: ["classic", "ap", "vendors", tenantId],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchVendors(tenantId, { sort: "name", limit: 200 }).then((found) => found.rows).catch(() => [] as Vendor[]),
  });
  const rows = vendors.data ?? [];
  return {
    rows,
    options: rows.filter((row) => row.active).map((row): Option => ({ value: row.id, label: row.name })),
    get: (id: string | null | undefined) => rows.find((row) => row.id === id),
    name: (id: string | null | undefined) => (id ? (rows.find((row) => row.id === id)?.name ?? "Facility") : ""),
  };
}

export type Vendors = ReturnType<typeof useVendors>;

/** Which old incoming-invoice bucket a bill sits in. */
export type InvoiceBucket = "inbox" | "inreview" | "approval" | "rejected";

export function bucketOf(bill: Bill): InvoiceBucket | null {
  if (bill.status === "void") return "rejected";
  if (bill.status === "matched") return "approval";
  if (bill.status === "entered") return bill.issues.length ? "inreview" : "inbox";
  return null;
}

/** The address of a vendor on one line. */
export function addressText(vendor: Vendor | undefined, kind?: string): string {
  const address = vendor?.addresses.find((item) => !kind || item.kind === kind) ?? vendor?.addresses[0];
  if (!address) return "";
  return [address.line1, address.line2, address.city, address.region, address.postal_code].filter(Boolean).join(", ");
}

/** An error line under a form. */
export function ErrorLine({ text }: { text: string }) {
  if (!text) return null;
  return (
    <div className="cc-alert" data-tone="error" role="alert">
      {text}
    </div>
  );
}
