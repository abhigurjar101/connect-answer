import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Filter, Info, Search, UserRound } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, fetchContacts, type Contact, type ContactSearch } from "../../../../features/contacts/api";
import { fetchPolicies } from "../../../../features/coverage/api";
import { fetchChecks, isEligibilityNotice } from "../../../../features/eligibility/api";
import { fetchOrders, STATUS_LABEL } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DateField, LoadState, NoAccess, SelectField, TextField, US_STATES, useClassicAccess, useClassicHeader } from "../../../components";
import { mdy, phone } from "../shared/format";
import "../shared/po.css";
import { contactAddress, newOrderPath, orderPath, patientPath, USER } from "./common";
import { useBranchOptions } from "./extras";
import "./patients.css";

/**
 * The old Patient Search (`Dashboard > Patient Search`): a filter card (Last Name, First
 * Name, Birth Date, Order Number, the legacy ids and Patient Id, with "More Criteria" for
 * address, policy, branch, email, mobile, status and tracking number), then one card per
 * patient found, each opening its orders. The legacy ids are the patient's and the order's
 * ids in an earlier system; "Search in Eligibility DB" also takes the patients of earlier
 * eligibility checks that match, and shows Eligibility's own notice when it is off.
 */

export interface PatientFilters {
  lastNm: string;
  firstNm: string;
  dob: string;
  orderNo: string;
  orderLike: boolean;
  orderLegacyId: string;
  patientId: string;
  legacyId: string;
  address1: string;
  address2: string;
  zip: string;
  city: string;
  state: string;
  policyNumber: string;
  branch: string;
  email: string;
  phoneNo: string;
  status: string;
  trackingNo: string;
  eligibility: boolean;
}

export const EMPTY_FILTERS: PatientFilters = {
  lastNm: "",
  firstNm: "",
  dob: "",
  orderNo: "",
  orderLike: false,
  orderLegacyId: "",
  patientId: "",
  legacyId: "",
  address1: "",
  address2: "",
  zip: "",
  city: "",
  state: "",
  policyNumber: "",
  branch: "",
  email: "",
  phoneNo: "",
  status: "",
  trackingNo: "",
  eligibility: false,
};

const STATUSES = [
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive" },
];

const has = (value: string, part: string) => !part || value.toLowerCase().includes(part.toLowerCase());

/** Whether a contact matches the filters the server could not apply. */
export function matches(contact: Contact, filters: PatientFilters): boolean {
  if (filters.status === "active" && !contact.active) return false;
  if (filters.status === "inactive" && contact.active) return false;
  if (filters.dob && contact.dob !== filters.dob) return false;
  if (!has(contact.last_name, filters.lastNm) || !has(contact.first_name, filters.firstNm)) return false;
  if (!has(contact.address, filters.address1) || !has(contact.address2, filters.address2)) return false;
  if (!has(contact.city, filters.city) || !has(contact.zip, filters.zip)) return false;
  if (filters.state && contact.state !== filters.state) return false;
  if (filters.branch && contact.branch_id !== filters.branch) return false;
  if (!has(contact.email, filters.email)) return false;
  const wanted = filters.phoneNo.replace(/\D/g, "");
  if (wanted && ![contact.mobile, contact.phone, contact.work_phone].some((number) => number.replace(/\D/g, "").includes(wanted))) return false;
  return true;
}

export interface SearchResult {
  contacts: Contact[];
  /** Eligibility's own answer when it could not be searched (switched off, not connected). */
  notice: string;
}

/** The server-side filters that find patients by an id kept elsewhere. */
export function lookupsOf(filters: PatientFilters): ContactSearch {
  const search: ContactSearch = {};
  if (filters.legacyId.trim()) search.legacy_ref = filters.legacyId.trim();
  if (filters.orderLegacyId.trim()) search.order_external_id = filters.orderLegacyId.trim();
  if (filters.trackingNo.trim()) search.tracking = filters.trackingNo.trim();
  return search;
}

async function search(tenantId: string, filters: PatientFilters): Promise<SearchResult> {
  const ids = new Set<string>();
  let narrowed = false;
  let notice = "";
  const lookups = lookupsOf(filters);
  if (Object.keys(lookups).length) {
    narrowed = true;
    const found = await fetchContacts(tenantId, { ...lookups, inactive: true, limit: 100 });
    for (const contact of found.rows) ids.add(contact.id);
  }
  if (filters.patientId.trim()) {
    narrowed = true;
    ids.add(filters.patientId.trim());
  }
  if (filters.orderNo.trim()) {
    narrowed = true;
    const found = await fetchOrders(tenantId, { number: filters.orderNo.trim(), limit: 100 });
    const wanted = filters.orderNo.trim().toLowerCase();
    for (const order of found.rows) {
      if (filters.orderLike ? order.number.toLowerCase().includes(wanted) : order.number.toLowerCase() === wanted) ids.add(order.contact_id);
    }
  }
  if (filters.policyNumber.trim()) {
    narrowed = true;
    const found = await fetchPolicies(tenantId, { member_id: filters.policyNumber.trim(), inactive: true, limit: 100 });
    for (const policy of found.rows) ids.add(policy.contact_id);
  }
  if (filters.eligibility) {
    const q = [filters.firstNm, filters.lastNm].filter((part) => part.trim()).join(" ").trim() || filters.policyNumber.trim();
    if (q) {
      try {
        const checks = await fetchChecks(tenantId, { q, limit: 100 });
        const fromChecks = checks.rows.map((check) => check.contact_id).filter((id): id is string => Boolean(id));
        if (fromChecks.length) {
          if (!narrowed) {
            const byName = await fetchContacts(tenantId, { q: [filters.lastNm, filters.firstNm].join(" ").trim() || undefined, inactive: filters.status !== "active", limit: 100 });
            for (const contact of byName.rows) ids.add(contact.id);
          }
          narrowed = true;
          for (const id of fromChecks) ids.add(id);
        }
      } catch (caught) {
        if (!isEligibilityNotice(caught)) throw caught;
        notice = messageOf(caught);
      }
    }
  }
  let contacts: Contact[];
  if (narrowed) {
    const loaded = await Promise.all([...ids].map((id) => fetchContact(tenantId, id).catch(() => null)));
    contacts = loaded.filter((contact): contact is Contact => contact !== null);
  } else {
    const q = [filters.lastNm, filters.firstNm].filter((part) => part.trim()).join(" ").trim() || filters.email.trim() || filters.phoneNo.replace(/\D/g, "") || undefined;
    const found = await fetchContacts(tenantId, { q, inactive: filters.status !== "active", branch_id: filters.branch || undefined, limit: 100 });
    contacts = found.rows;
  }
  return { contacts: contacts.filter((contact) => matches(contact, filters)), notice };
}

function PatientOrders({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const orders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId, limit: 50 }),
  });
  return (
    <LoadState loading={orders.isPending} error={orders.error}>
      {orders.data?.rows.length ? (
        <div className="pt-orders">
          {orders.data.rows.map((order) => (
            <div key={order.id} className="pt-order">
              <span>
                <b>Order No: </b>
                <Link to={orderPath(order.id)}>{order.number}</Link>
              </span>
              <span>{order.order_type}</span>
              <span>{STATUS_LABEL[order.status] ?? order.status}</span>
              <span>
                <b>Setup Date: </b>
                {mdy(order.order_date) || "--"}
              </span>
              <span>
                <b>Date Needed: </b>
                {mdy(order.needed_date) || "--"}
              </span>
            </div>
          ))}
        </div>
      ) : (
        <p className="pt-muted">No orders found.</p>
      )}
    </LoadState>
  );
}

function PatientCard({ contact }: { contact: Contact }) {
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState(false);
  const access = useClassicAccess();
  return (
    <article className="cc-card pt-result" aria-label={`Patient ${contact.last_name}, ${contact.first_name}`}>
      <div className="pt-result-row">
        <UserRound size={22} className="pt-result-icon" aria-hidden />
        <span>
          <b>Patient Name: </b>
          <Link to={patientPath(contact.id)}>
            {contact.last_name ? `${contact.last_name}, ` : ""}
            {contact.first_name}
          </Link>
        </span>
        <span className={contact.active ? "pt-status" : "pt-status pt-status-off"}>{contact.active ? "Active" : "Inactive"}</span>
        <span>
          <b>DOB: </b>
          {mdy(contact.dob) || "--"}
        </span>
        <span>
          <b>Mobile: </b>
          {contact.mobile ? phone(contact.mobile) : "--"}
        </span>
        <button type="button" className="cc-icon-button" aria-label="More information" aria-expanded={info} onClick={() => setInfo(!info)}>
          <Info size={16} aria-hidden />
        </button>
        <span className="po-space" style={{ flex: 1 }} />
        {access.canWrite("orders.change") ? (
          <Link className="cc-btn cc-btn-stroked po-small" to={newOrderPath(contact.id)}>
            Add Order
          </Link>
        ) : null}
      </div>
      {info ? (
        <dl className="po-facts pt-info">
          <div>
            <dt>Home Phone</dt>
            <dd>{contact.phone ? phone(contact.phone) : "--"}</dd>
          </div>
          <div>
            <dt>Work Phone</dt>
            <dd>{contact.work_phone ? phone(contact.work_phone) : "--"}</dd>
          </div>
          <div>
            <dt>Email</dt>
            <dd>{contact.email || "--"}</dd>
          </div>
          <div>
            <dt>Address</dt>
            <dd>{contactAddress(contact) || "--"}</dd>
          </div>
          <div>
            <dt>Last Updated Date</dt>
            <dd>{mdy(contact.updated_at)}</dd>
          </div>
        </dl>
      ) : null}
      <button type="button" className="po-link pt-order-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />} Order:
      </button>
      {open ? <PatientOrders contactId={contact.id} /> : null}
    </article>
  );
}

export function PatientSearchPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const [form, setForm] = useState<PatientFilters>(EMPTY_FILTERS);
  const [more, setMore] = useState(false);
  const [submitted, setSubmitted] = useState<PatientFilters | null>(null);
  const [problem, setProblem] = useState("");
  const branches = useBranchOptions();
  const set = (change: Partial<PatientFilters>) => setForm((current) => ({ ...current, ...change }));

  const results = useQuery({
    queryKey: ["classic", "po", "patient-search", tenant.id, submitted],
    enabled: submitted !== null,
    retry: false,
    queryFn: () => search(tenant.id, submitted!),
  });

  const header = useMemo(
    () => ({
      actions: access.canWrite("contacts.change") ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(`${USER}/patientManagement/new`)}>
          Add Patient
        </button>
      ) : undefined,
    }),
    [access, navigate],
  );
  useClassicHeader(header);
  if (access.known && !access.can("contacts.see")) return <NoAccess permission="contacts.see" what="patient search" />;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const given = Object.entries(form).some(([key, value]) => key !== "orderLike" && typeof value === "string" && value.trim());
    if (!given) {
      setProblem("Enter at least one search criteria.");
      return;
    }
    if (form.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email)) {
      setProblem("Invalid Email Format.");
      return;
    }
    setProblem("");
    setSubmitted({ ...form });
  };

  const clear = () => {
    setForm(EMPTY_FILTERS);
    setSubmitted(null);
    setProblem("");
  };

  return (
    <div>
      <form className="po-filters" aria-label="Patient search" onSubmit={submit}>
        <div className="pt-filter-row">
          <TextField label="Last Name" autoFocus value={form.lastNm} onChange={(event) => set({ lastNm: event.target.value })} />
          <TextField label="First Name" value={form.firstNm} onChange={(event) => set({ firstNm: event.target.value })} />
          <DateField label="Birth Date" value={form.dob} onChange={(event) => set({ dob: event.target.value })} />
          <TextField
            label={`Order Number ${form.orderLike ? "(Like)" : "(Exact)"}`}
            value={form.orderNo}
            hint={form.orderLike ? "Matches part of the number" : "Matches the whole number"}
            onChange={(event) => set({ orderNo: event.target.value })}
          />
          <Checkbox label="Like search" checked={form.orderLike} onChange={(event) => set({ orderLike: event.target.checked })} />
          <TextField label="Order Legacy Id" value={form.orderLegacyId} onChange={(event) => set({ orderLegacyId: event.target.value })} />
          <TextField label="Patient Id" value={form.patientId} onChange={(event) => set({ patientId: event.target.value })} />
          <TextField label="Patient Legacy Id" value={form.legacyId} onChange={(event) => set({ legacyId: event.target.value })} />
          <button type="button" className="cc-icon-button" title="More Criteria" aria-label="More Criteria" aria-expanded={more} onClick={() => setMore(!more)}>
            <Filter size={18} aria-hidden />
          </button>
        </div>
        {more ? (
          <div className="pt-filter-row pt-filter-more">
            <TextField label="Address 1" value={form.address1} onChange={(event) => set({ address1: event.target.value })} />
            <TextField label="Address 2" value={form.address2} onChange={(event) => set({ address2: event.target.value })} />
            <TextField label="Zip Code" value={form.zip} onChange={(event) => set({ zip: event.target.value })} />
            <TextField label="City" value={form.city} onChange={(event) => set({ city: event.target.value })} />
            <SelectField label="State" placeholder="Select" options={US_STATES.map(([code, name]) => ({ value: code, label: name }))} value={form.state} onChange={(event) => set({ state: event.target.value })} />
            <TextField label="Insurance Policy" value={form.policyNumber} onChange={(event) => set({ policyNumber: event.target.value })} />
            <SelectField label="Branch Office" options={branches} placeholder="Select" value={form.branch} onChange={(event) => set({ branch: event.target.value })} />
            <TextField label="Email ID" value={form.email} onChange={(event) => set({ email: event.target.value })} />
            <TextField label="Mobile Number" value={form.phoneNo} onChange={(event) => set({ phoneNo: event.target.value })} />
            <SelectField label="Status" placeholder="Select" options={STATUSES} value={form.status} onChange={(event) => set({ status: event.target.value })} />
            <TextField label="Tracking No." value={form.trackingNo} onChange={(event) => set({ trackingNo: event.target.value })} />
          </div>
        ) : null}
        <div className="po-actions">
          <Checkbox label="Search in Eligibility DB" checked={form.eligibility} onChange={(event) => set({ eligibility: event.target.checked })} />
          <button type="submit" className="cc-btn" disabled={!access.can("contacts.see")}>
            <Search size={14} aria-hidden /> Search
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={clear}>
            Clear
          </button>
        </div>
        {problem ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {problem}
          </div>
        ) : null}
      </form>
      {submitted === null ? (
        <div className="cc-card pt-nodata">Search for a patient to see results.</div>
      ) : (
        <LoadState loading={results.isPending} error={results.error} onRetry={() => void results.refetch()}>
          {results.data?.notice ? (
            <div className="cc-alert" data-tone="info" role="status">
              {results.data.notice}
            </div>
          ) : null}
          {results.data?.contacts.length === 0 ? <div className="cc-card po-empty">No records found.</div> : null}
          {results.data?.contacts.map((contact) => <PatientCard key={contact.id} contact={contact} />)}
        </LoadState>
      )}
    </div>
  );
}
