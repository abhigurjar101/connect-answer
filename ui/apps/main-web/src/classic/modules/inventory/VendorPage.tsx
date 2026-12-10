import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import type { PayablesAddressModel } from "@connect/api-contracts";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { BLANK_VENDOR_DETAILS, fetchVendorDetails, fetchVendorHistory, saveVendorDetails, type VendorDetails } from "../../../features/inventory/purchasing";
import { addVendor, fetchVendor, saveVendor, type Vendor, type VendorInput } from "../../../features/payables/api";
import { addNote, fetchNotes } from "../../../features/payables/invoiceApi";
import {
  AddressBlock,
  Checkbox,
  EMPTY_ADDRESS,
  formatAddress,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  zipError,
  type AddressValue,
} from "../../components";
import { dateTimeText, PATHS, useListOptions, useLookups, withCurrent } from "./lib";
import { AuditGrid, DocumentsTab, Section, useRunner, type AuditRow } from "./parts";
import { VendorProductsTab } from "./VendorProductsTab";

/** The old Add / Edit Vendor page with its tabs: Vendor, Vendor Products, Documents and
 *  Audit. Vendors are the payables module's. */

export const TERMS = [
  { value: "0", label: "Due on Receipt" },
  { value: "10", label: "Net 10" },
  { value: "15", label: "Net 15" },
  { value: "30", label: "Net 30" },
  { value: "45", label: "Net 45" },
  { value: "60", label: "Net 60" },
  { value: "90", label: "Net 90" },
];

const ADDRESS_TYPES = [
  { value: "order_from", label: "Order From" },
  { value: "remit_to", label: "Remit To" },
  { value: "other", label: "Other" },
];

const addressTypeText = (kind: string | undefined) => ADDRESS_TYPES.find((row) => row.value === kind)?.label ?? "Other";

interface VendorForm {
  name: string;
  code: string;
  terms: string;
  phone: string;
  email: string;
  active: boolean;
  addresses: PayablesAddressModel[];
}

const blank: VendorForm = {
  name: "",
  code: "",
  terms: "30",
  phone: "",
  email: "",
  active: true,
  addresses: [],
};

const formOf = (vendor: Vendor): VendorForm => ({
  name: vendor.name,
  code: vendor.code,
  terms: String(vendor.terms_days),
  phone: vendor.phone,
  email: vendor.email,
  active: vendor.active,
  addresses: vendor.addresses,
});

function VendorFormTab({ vendor, saved }: { vendor: Vendor | null; saved: VendorDetails | null }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const [details, setDetails] = useState<VendorDetails>(saved ?? BLANK_VENDOR_DETAILS);
  const [note, setNote] = useState("");
  const companyTypes = withCurrent(useListOptions("company_type"), details.company_type);
  const setDetail = (key: keyof VendorDetails, value: string) => setDetails((current) => ({ ...current, [key]: value }));
  const notes = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-notes", vendor?.id],
    enabled: Boolean(vendor),
    retry: false,
    queryFn: () => fetchNotes(tenant.id, "vendor", vendor!.id),
  });
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const [form, setForm] = useState<VendorForm>(() => (vendor ? formOf(vendor) : blank));
  const [kind, setKind] = useState("order_from");
  const [address, setAddress] = useState<AddressValue>(EMPTY_ADDRESS);
  const [editing, setEditing] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const canSave = access.canWrite("payables.change");
  const set = <K extends keyof VendorForm>(key: K, value: VendorForm[K]) => setForm((current) => ({ ...current, [key]: value }));

  const addAddress = () => {
    const found: Record<string, string> = {};
    if (!address.line1.trim()) found.line1 = "Address 1 is Required";
    if (!address.city.trim()) found.city = "City is Required";
    const zip = zipError(address.postal_code);
    if (address.postal_code && zip) found.zip = zip;
    setErrors(found);
    if (Object.keys(found).length) return;
    const entry: PayablesAddressModel = {
      kind: kind as PayablesAddressModel["kind"],
      line1: address.line1.trim(),
      line2: address.line2.trim(),
      city: address.city.trim(),
      region: address.state,
      postal_code: address.postal_code.trim(),
      country: "US",
    };
    set("addresses", editing === null ? [...form.addresses, entry] : form.addresses.map((row, index) => (index === editing ? entry : row)));
    setAddress(EMPTY_ADDRESS);
    setEditing(null);
  };

  const edit = (index: number) => {
    const row = form.addresses[index]!;
    setKind(row.kind ?? "other");
    setAddress({
      line1: row.line1,
      line2: row.line2 ?? "",
      city: row.city ?? "",
      state: row.region ?? "",
      postal_code: row.postal_code ?? "",
    });
    setEditing(index);
  };

  const save = () => {
    const found: Record<string, string> = {};
    if (!form.name.trim()) found.name = "Vendor is Required";
    if (form.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim())) found.email = "Enter a valid E-mail";
    if (details.website.trim() && !/^(https?:\/\/)?[^\s.]+\.[^\s]+$/.test(details.website.trim())) found.website = "Enter a valid Website";
    if (details.fax.trim() && !/^[\d\s()+.-]{7,25}$/.test(details.fax.trim())) found.fax = "Enter the Fax as xxx-xxx-xxxx";
    setErrors(found);
    if (Object.keys(found).length) return;
    const input: VendorInput = {
      name: form.name,
      code: form.code,
      email: form.email,
      phone: form.phone,
      addresses: form.addresses,
      terms_days: Number(form.terms),
      currency: vendor?.currency ?? "USD",
      tax_form_received: vendor?.tax_form_received ?? false,
      remittance_secret_ref: vendor?.remittance_secret_ref ?? "",
      active: form.active,
    };
    void run(
      async () => {
        const saved = vendor ? await saveVendor(tenant.id, vendor.id, input) : await addVendor(tenant.id, input);
        await saveVendorDetails(tenant.id, saved.id, details);
        if (note.trim()) {
          await addNote(tenant.id, "vendor", saved.id, note);
          setNote("");
        }
        await client.invalidateQueries({
          queryKey: ["classic-inventory", tenant.id],
        });
        if (!vendor) void navigate(PATHS.vendor(saved.id), { replace: true });
        return saved;
      },
      vendor ? "Vendor updated successfully." : "Vendor added successfully.",
    );
  };

  return (
    <div className="inv-page">
      <Section title="General Information">
        <FormGrid>
          <SelectField
            label="Company Type"
            options={companyTypes}
            placeholder="Select"
            value={details.company_type}
            onChange={(event) => setDetail("company_type", event.target.value)}
          />
          <TextField label="Vendor" required value={form.name} onChange={(event) => set("name", event.target.value)} error={errors.name} maxLength={200} />
          <TextField label="Account No" value={form.code} onChange={(event) => set("code", event.target.value)} maxLength={40} />
          <SelectField label="Terms" options={TERMS} value={form.terms} onChange={(event) => set("terms", event.target.value)} />
          <TextField label="Website" value={details.website} onChange={(event) => setDetail("website", event.target.value)} error={errors.website} maxLength={200} />
          <TextField label="Legacy Vendor ID" value={vendor?.source === "legacy" ? vendor.code : ""} readOnly disabled />
          <Checkbox label="Active" checked={form.active} onChange={(event) => set("active", event.target.checked)} />
        </FormGrid>
      </Section>
      <Section title="Contact Information">
        <FormGrid>
          <SelectField label="Address Type" options={ADDRESS_TYPES} value={kind} onChange={(event) => setKind(event.target.value)} />
          <TextField label="Contact Name" value={details.contact_name} onChange={(event) => setDetail("contact_name", event.target.value)} maxLength={120} />
          <TextField label="Phone" value={form.phone} onChange={(event) => set("phone", event.target.value)} placeholder="xxx-xxx-xxxx" />
          <TextField label="Fax" placeholder="xxx-xxx-xxxx" value={details.fax} onChange={(event) => setDetail("fax", event.target.value)} error={errors.fax} maxLength={25} />
          <TextField label="E-mail" type="email" value={form.email} onChange={(event) => set("email", event.target.value)} error={errors.email} />
        </FormGrid>
        <AddressBlock value={address} onChange={setAddress} />
        {errors.line1 || errors.city || errors.zip ? (
          <p className="cc-field-error" role="alert">
            {[errors.line1, errors.city, errors.zip].filter(Boolean).join(". ")}
          </p>
        ) : null}
        <div className="inv-footer" style={{ justifyContent: "flex-start" }}>
          <button type="button" className="cc-btn cc-btn-accent" onClick={addAddress}>
            {editing === null ? "Add" : "Update"}
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setAddress(EMPTY_ADDRESS);
              setEditing(null);
            }}
          >
            Cancel
          </button>
        </div>
        {form.addresses.length ? (
          <div className="inv-lines">
            <table>
              <thead>
                <tr>
                  <th>No.</th>
                  <th>Address Type</th>
                  <th>Address</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {form.addresses.map((row, index) => (
                  <tr key={index}>
                    <td>{index + 1}</td>
                    <td>{addressTypeText(row.kind)}</td>
                    <td>
                      {formatAddress({
                        line1: row.line1,
                        line2: row.line2 ?? "",
                        city: row.city ?? "",
                        state: row.region ?? "",
                        postal_code: row.postal_code ?? "",
                      })}
                    </td>
                    <td>
                      <button type="button" className="inv-icon-btn" aria-label={`Update address ${index + 1}`} onClick={() => edit(index)}>
                        <Pencil size={15} />
                      </button>
                      <button
                        type="button"
                        className="inv-icon-btn inv-danger"
                        aria-label={`Delete address ${index + 1}`}
                        onClick={() =>
                          set(
                            "addresses",
                            form.addresses.filter((_, at) => at !== index),
                          )
                        }
                      >
                        <Trash2 size={15} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Section>
      <Section title="Note">
        <TextArea label="Note" placeholder="Notes" value={note} onChange={(event) => setNote(event.target.value)} maxLength={2000} hint="Added to the vendor's notes when saved." />
        {notes.data?.length ? (
          <ul className="inv-notes">
            {[...notes.data]
              .sort((a, b) => b.at.localeCompare(a.at))
              .map((row) => (
                <li key={row.id}>
                  <span className="inv-muted">
                    {dateTimeText(row.at)} {lookups.person(row.by_user)}
                  </span>{" "}
                  {row.text}
                </li>
              ))}
          </ul>
        ) : null}
      </Section>
      <div className="inv-footer">
        {canSave ? (
          <button type="button" className="cc-btn inv-green" disabled={busy} onClick={save}>
            {vendor ? "Update" : "Save"}
          </button>
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(PATHS.vendors)}>
          Cancel
        </button>
      </div>
    </div>
  );
}

/** The vendor's audit: added, which fields and details changed (never their values),
 *  switched off or on. */
function VendorAuditTab({ vendor }: { vendor: Vendor }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const history = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-history", vendor.id, vendor.updated_at],
    retry: false,
    queryFn: () => fetchVendorHistory(tenant.id, vendor.id),
  });
  const word = (status: string | null | undefined) => (status === "active" ? "Active" : status === "inactive" ? "Inactive" : (status ?? ""));
  const rows: AuditRow[] = (history.data ?? []).flatMap((move, index) => {
    const by = lookups.person(move.by_user) || move.origin;
    if (!move.from_status) return [{ id: `${index}`, at: move.at, action: "Added", field: "Vendor", before: "", after: word(move.to_status), by }];
    const changed = move.reason.startsWith("changed: ") ? move.reason.slice(9).split(", ") : [];
    const rowsFor: AuditRow[] = changed.map((field, at) => ({ id: `${index}-${at}`, at: move.at, action: "Updated", field, before: "", after: "", by }));
    if (move.from_status !== move.to_status)
      rowsFor.push({ id: `${index}-status`, at: move.at, action: "Updated", field: "Status", before: word(move.from_status), after: word(move.to_status), by });
    if (!rowsFor.length) rowsFor.push({ id: `${index}`, at: move.at, action: "Updated", field: move.reason, before: "", after: "", by });
    return rowsFor;
  });
  return (
    <Section title="Audit">
      <AuditGrid rows={rows.sort((a, b) => b.at.localeCompare(a.at))} loading={history.isPending} error={history.error} />
    </Section>
  );
}

const TABS = ["vendor", "vendorProducts", "document", "audit"] as const;

export function VendorPage() {
  const { vendorId } = useParams();
  const { tenant } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const tab = TABS.find((key) => key === params.get("tab")) ?? "vendor";
  const vendor = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor", vendorId],
    enabled: Boolean(vendorId),
    retry: false,
    queryFn: () => fetchVendor(tenant.id, vendorId!),
  });
  const details = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-details", vendorId],
    enabled: Boolean(vendorId),
    retry: false,
    queryFn: () => fetchVendorDetails(tenant.id, vendorId!),
  });
  const title = vendorId ? (tab === "vendorProducts" ? "Vendor Products" : "Edit Vendor") : "Add Vendor";
  const header = useMemo(() => ({ title }), [title]);
  useClassicHeader(header);

  if (!vendorId) return <VendorFormTab vendor={null} saved={null} />;
  return (
    <LoadState loading={vendor.isPending || details.isPending} error={vendor.error ?? details.error} onRetry={() => void Promise.all([vendor.refetch(), details.refetch()])}>
      {vendor.data && details.data ? (
        <Tabs
          label="Vendor"
          value={tab}
          onChange={(next) => setParams({ tab: next }, { replace: true })}
          items={[
            {
              id: "vendor",
              label: "Vendor",
              content: <VendorFormTab key={`${vendor.data.updated_at}-${details.dataUpdatedAt}`} vendor={vendor.data} saved={details.data} />,
            },
            {
              id: "vendorProducts",
              label: "Vendor Products",
              content: <VendorProductsTab vendor={vendor.data} />,
            },
            {
              id: "document",
              label: "Documents",
              content: <DocumentsTab ownerType="payables_vendor" ownerId={vendor.data.id} />,
            },
            {
              id: "audit",
              label: "Audit",
              content: <VendorAuditTab vendor={vendor.data} />,
            },
          ]}
        />
      ) : null}
    </LoadState>
  );
}
