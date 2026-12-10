import { Check, Search, X } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContacts } from "../../../../features/contacts/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, DateField, FormGrid, SelectField, TextField, useClassicHeader, type GridColumn } from "../../../components";
import { ComplianceHeaderActions } from "./ComplianceHeader";
import {
  ALL_BUCKET,
  complianceType,
  fetchBucketDevices,
  fmtDate,
  STATUS_LABEL,
  useBranchNames,
  useDeviceFacts,
  useDeviceRecords,
  useFilterChoices,
  useMakerLabels,
  type DeviceFilters,
  type DeviceStatus,
} from "./data";
import type { Device } from "../../../../features/compliance/api";
import { devicePath, toRows, type ComplianceRow } from "./rows";
import "./compliance.css";

/**
 * The old "All Patient" search of the compliance area: the search form, then every
 * monitored device of the patients found in the old grid's columns.
 *
 * The name finds patients; the ordering doctor, branch office, insurance provider,
 * manufacturer, technician and initial compliance narrow the devices on the server; the
 * patient id (the first characters of the patient's id, as shown) and birth date narrow
 * what was found. The existing product's legacy ids are never sent to a browser, so the
 * legacy id field and column are left out.
 */

interface Form {
  lastName: string;
  firstName: string;
  dob: string;
  patientId: string;
  doctor: string;
  branchId: string;
  payer: string;
  maker: string;
  technician: string;
  initial: string;
}

const EMPTY: Form = { lastName: "", firstName: "", dob: "", patientId: "", doctor: "", branchId: "", payer: "", maker: "", technician: "", initial: "" };

const INITIAL = [
  { value: "Y", label: "Compliant" },
  { value: "N", label: "Non-Compliant" },
];

/** At most this many patients are read for a name search, and devices for a search without one. */
const LIMIT = 50;

export function CompliancePatientSearch() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const branches = useBranchNames();
  const [form, setForm] = useState<Form>(EMPTY);
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dobFilter, setDobFilter] = useState("");
  const records = useDeviceRecords(devices ?? []);
  const facts = useDeviceFacts(devices ?? []);
  const makerLabel = useMakerLabels();
  const choices = useFilterChoices();
  const choiceOptions = (kind: "doctors" | "payers" | "makers" | "technicians") =>
    (choices.data?.[kind] ?? []).map((choice) => ({ value: choice.value, label: choice.label }));
  const header = useMemo(() => ({ actions: <ComplianceHeaderActions allPatient={false} /> }), []);
  useClassicHeader(header);

  const set = (patch: Partial<Form>) => setForm((current) => ({ ...current, ...patch }));

  const search = async (event?: FormEvent) => {
    event?.preventDefault();
    setBusy(true);
    setError("");
    try {
      const status: DeviceStatus[] | undefined = form.initial === "Y" ? ["met"] : form.initial === "N" ? ["not_met"] : undefined;
      const name = [form.firstName.trim(), form.lastName.trim()].filter(Boolean).join(" ");
      const filters: DeviceFilters = {};
      if (form.doctor) filters.prescriber_npi = form.doctor;
      if (form.branchId) filters.branch_id = form.branchId;
      if (form.payer) filters.payer_id = form.payer;
      if (form.maker) filters.maker = form.maker;
      if (form.technician) filters.technician_id = form.technician;
      let found: Device[] = [];
      let truncated = false;
      if (name) {
        const people = await fetchContacts(tenant.id, { q: name, limit: LIMIT });
        truncated = people.total > people.rows.length;
        const matching = people.rows.filter(
          (person) =>
            (!form.lastName.trim() || person.last_name.toLowerCase().startsWith(form.lastName.trim().toLowerCase())) &&
            (!form.firstName.trim() || person.first_name.toLowerCase().startsWith(form.firstName.trim().toLowerCase())) &&
            (!form.dob || person.dob === form.dob),
        );
        const pages = await Promise.all(matching.map((person) => fetchBucketDevices(tenant.id, ALL_BUCKET, { contactId: person.id, status, limit: 200, filters })));
        found = pages.flatMap((page) => page.rows);
      } else {
        const page = await fetchBucketDevices(tenant.id, ALL_BUCKET, { status, limit: 200, filters });
        truncated = page.total > page.rows.length;
        found = page.rows;
      }
      const patientId = form.patientId.trim().toLowerCase();
      if (patientId) found = found.filter((device) => device.contact_id.toLowerCase().startsWith(patientId));
      // Without a name the birth date is matched once the patients are read.
      setDobFilter(name ? "" : form.dob);
      setDevices(found);
      setMore(truncated);
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const clear = () => {
    setForm(EMPTY);
    setDevices(null);
    setDobFilter("");
    setError("");
  };

  const rows = useMemo(() => {
    const all = toRows(devices ?? [], records.contacts, records.orders);
    return dobFilter ? all.filter((row) => row.contact?.dob === dobFilter) : all;
  }, [devices, records.contacts, records.orders, dobFilter]);

  const columns: GridColumn<ComplianceRow>[] = [
    {
      id: "isCmplMet",
      header: "Initial Compliance",
      width: 130,
      sortable: false,
      value: (row) => (row.device.status === "met" ? "Compliant" : row.device.status === "not_met" ? "Non-Compliant" : ""),
      cell: (row) =>
        row.device.status === "met" ? (
          <Check size={18} color="green" aria-label="Compliant" />
        ) : row.device.status === "not_met" ? (
          <X size={18} color="red" aria-label="Non-Compliant" />
        ) : null,
      filter: { options: INITIAL.map((option) => ({ value: option.label, label: option.label })) },
    },
    { id: "cmplPercentage", header: "Compliance Percentage(%)", align: "right", value: (row) => facts.get(row.id)?.percent ?? "" },
    { id: "patientId", header: "Patient Id", value: (row) => row.device.contact_id.slice(0, 8) },
    {
      id: "patientFullName",
      header: "Patient Name",
      width: 160,
      value: (row) => row.patient,
      cell: (row) => <Link to={devicePath(ALL_BUCKET.id, row.id)}>{row.patient}</Link>,
    },
    { id: "patientDOB", header: "DOB", filter: false, sortable: false, value: (row) => fmtDate(row.contact?.dob) },
    { id: "branchOfficeName", header: "Branch", value: (row) => branches.name(row.device.branch_id) },
    { id: "insuranceProvName", header: "Insurance Provider", value: (row) => facts.get(row.id)?.primary_payer ?? "" },
    { id: "cmplManuTypeDsc", header: "Manufacturer", value: (row) => makerLabel(row.device.maker) },
    { id: "cmplSetupTypeDsc", header: "Compliance Type", value: (row) => complianceType(row.device) },
    { id: "cmplSetupDate", header: "Compliance Setup Date", value: (row) => fmtDate(row.device.setup_on) },
    { id: "orderTypeDsc", header: "Order Type", value: (row) => row.order?.order_type ?? "" },
    { id: "workflowName", header: "Workflow", value: (row) => STATUS_LABEL[row.device.status] ?? row.device.status },
    { id: "technicianName", header: "Technician", value: (row) => facts.get(row.id)?.technician ?? "" },
    { id: "orderingPhyName", header: "Ordering Doctor", value: (row) => row.order?.prescriber_name ?? "" },
    { id: "orderingPhyNPI", header: "Ordering Doctor NPI", value: (row) => row.order?.prescriber_npi ?? "" },
    {
      id: "action",
      header: "Action",
      width: 136,
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <Link className="cc-btn cc-btn-stroked" to={devicePath(ALL_BUCKET.id, row.id, "internalNotes")} onClick={(event) => event.stopPropagation()}>
          Notes
        </Link>
      ),
    },
  ];

  return (
    <div>
      <form className="cc-card" style={{ padding: "12px 12px 0", marginBottom: 8 }} onSubmit={(event) => void search(event)} aria-label="Patient search">
        <FormGrid>
          <TextField label="Last Name" autoFocus value={form.lastName} onChange={(event) => set({ lastName: event.target.value })} />
          <TextField label="First Name" value={form.firstName} onChange={(event) => set({ firstName: event.target.value })} />
          <DateField label="Birth Date" value={form.dob} onChange={(event) => set({ dob: event.target.value })} />
          <TextField label="Patient Id" value={form.patientId} maxLength={36} onChange={(event) => set({ patientId: event.target.value })} />
          <SelectField label="Ordering Doctor" placeholder="Select" options={choiceOptions("doctors")} value={form.doctor} onChange={(event) => set({ doctor: event.target.value })} />
          <SelectField
            label="Branch Office"
            placeholder="Select"
            options={branches.list.map((branch) => ({ value: branch.id, label: branch.name }))}
            value={form.branchId}
            onChange={(event) => set({ branchId: event.target.value })}
          />
          <SelectField label="Insurance Provider" placeholder="Select" options={choiceOptions("payers")} value={form.payer} onChange={(event) => set({ payer: event.target.value })} />
          <SelectField label="Manufacturer" placeholder="Select" options={choiceOptions("makers")} value={form.maker} onChange={(event) => set({ maker: event.target.value })} />
          <SelectField label="Technician" placeholder="Select" options={choiceOptions("technicians")} value={form.technician} onChange={(event) => set({ technician: event.target.value })} />
          <SelectField label="Initial Compliance" placeholder="Select" options={INITIAL} value={form.initial} onChange={(event) => set({ initial: event.target.value })} />
          <div className="cc-field" style={{ flexDirection: "row", alignItems: "flex-end", gap: 8, justifyContent: "flex-end" }}>
            <button type="submit" className="cc-btn" disabled={busy}>
              <Search size={16} aria-hidden />
              Search
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={clear}>
              Clear
            </button>
          </div>
        </FormGrid>
      </form>
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      {devices === null && !error ? (
        <div className="cc-card ccm-empty">No data found. Search first to see the patients.</div>
      ) : null}
      {devices !== null ? (
        <div className="cc-card" style={{ padding: 12 }}>
          {more ? <p className="ccm-note-line">More patients match than are shown here. Narrow the search to see them all.</p> : null}
          <DataGrid
            label="Compliance patients"
            columns={columns}
            rows={rows}
            rowKey={(row) => row.id}
            loading={busy}
            onRowClick={(row) => void navigate(devicePath(ALL_BUCKET.id, row.id))}
            storageKey="compliance-patient-search"
            exportName="compliance-patients"
          />
        </div>
      ) : null}
    </div>
  );
}
