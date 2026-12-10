import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Power } from "lucide-react";
import { useMemo, useState } from "react";

import type { ContactAddressModel } from "@connect/api-contracts";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import {
  addContact,
  addLink,
  fetchContact,
  fetchLinks,
  inputOf,
  noContact,
  removeLink,
  saveContact,
  saveProfile,
  setContactActive,
  type Contact,
  type ContactInput,
  type PatientProfileInput,
} from "../../../../../features/contacts/api";
import { fetchAlerts, fetchClinical } from "../../../../../features/contacts/recordApi";
import { fetchPolicies } from "../../../../../features/coverage/api";
import { runCheck } from "../../../../../features/eligibility/api";
import { fetchOrders } from "../../../../../features/orders/api";
import { fetchDeviceSettings, saveDeviceSettings } from "../../../../../features/orders/orderTypesApi";
import { fetchPortalContact, invitePatient, setPortalAccess } from "../../../../../features/portal/api";
import { messageOf } from "../../../../../lib/api";
import {
  Checkbox,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  US_STATES,
  useClassicAccess,
  useClassicToast,
  useConfirm,
} from "../../../../components";
import { usePeople } from "../../shared/lookups";
import { digits, patientErrors, usePatientLists } from "../common";
import {
  addListed,
  ALERT_OPTIONS,
  profileInput,
  setAlert,
  ssnError,
  ssnText,
  useBranchOptions,
  useContactLists,
  useDoctors,
  useMakers,
  useProfile,
  type PatientExtras,
} from "../extras";
import { ContactDetailFields, MainAddress, NameFields } from "../PatientFields";
import { ConsentSection } from "./ConsentSection";

/**
 * The old Patient Information tab: the patient's details (with Patient Portal Access at the
 * top), Contact Details, Additional Details, Addresses and Additional Contacts, then the
 * buttons along the bottom (Sync With Eligibility DB, Change Device Settings, Send Patient
 * Portal Link, Save). The details beside the medical part (SSN, legacy id, group, doctor,
 * technician, compliance set-up) are the patient profile's `extra`; Set Alert, Disease and
 * Allergy add to the patient's alerts, conditions and allergies.
 */

const FEET = Array.from({ length: 9 }, (_, index) => ({ value: String(index), label: String(index) }));
const INCHES = Array.from({ length: 12 }, (_, index) => ({ value: String(index), label: String(index) }));

/** Body mass index from feet, inches and pounds; "" when not all are given. */
export function bmiOf(feet: number | null | undefined, inches: number | null | undefined, pounds: number | null | undefined): string {
  if (feet === null || feet === undefined || pounds === null || pounds === undefined) return "";
  const total = feet * 12 + (inches ?? 0);
  if (total <= 0 || pounds <= 0) return "";
  return ((pounds / (total * total)) * 703).toFixed(1);
}

function PortalAccess({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const portal = useQuery({
    queryKey: ["classic", "po", "portal", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchPortalContact(tenant.id, contactId),
  });
  const change = useMutation({
    mutationFn: (enabled: boolean) => setPortalAccess(tenant.id, contactId, enabled),
    onSuccess: () => {
      toast.success("Patient portal access saved successfully.");
      void client.invalidateQueries({ queryKey: ["classic", "po", "portal", tenant.id, contactId] });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  if (portal.isError) return null;
  return (
    <Checkbox
      label="Patient Portal Access"
      disabled={portal.isPending || change.isPending}
      checked={Boolean(portal.data?.enabled)}
      onChange={(event) => change.mutate(event.target.checked)}
    />
  );
}

export function SendPortalLinkDialog({ contactId, onClose }: { contactId: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [channel, setChannel] = useState<"text" | "email">("text");
  const [days, setDays] = useState("7");
  const send = useMutation({
    mutationFn: () => invitePatient(tenant.id, contactId, channel, Number(days) || 7),
    onSuccess: () => {
      toast.success("Patient portal link sent successfully.");
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Send Patient Portal Link"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={send.isPending} onClick={() => send.mutate()}>
            Send
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Send By"
          options={[
            { value: "text", label: "Text Message" },
            { value: "email", label: "Email" },
          ]}
          value={channel}
          onChange={(event) => setChannel(event.target.value as "text" | "email")}
        />
        <TextField label="Link valid for (days)" type="number" min={1} max={30} value={days} onChange={(event) => setDays(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

const EMPTY_ADDRESS: ContactAddressModel = { kind: "", line1: "", line2: "", city: "", state: "", zip: "", county: "", notes: "", active: true };

function AddressDialog({ value, onClose, onSave }: { value: ContactAddressModel; onClose: () => void; onSave: (address: ContactAddressModel) => void }) {
  const lists = usePatientLists();
  const [form, setForm] = useState<ContactAddressModel>(value);
  const [error, setError] = useState("");
  const set = (change: Partial<ContactAddressModel>) => setForm((current) => ({ ...current, ...change }));
  return (
    <Dialog
      title="Addresses"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn"
            onClick={() => {
              if (!form.kind || !form.line1?.trim()) {
                setError("Address Type and Address 1 are required.");
                return;
              }
              onSave(form);
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Address Type" required placeholder="Select" options={lists.optionsOf("address_type")} value={form.kind ?? ""} onChange={(event) => set({ kind: event.target.value })} />
        <TextField label="Address 1" required value={form.line1 ?? ""} onChange={(event) => set({ line1: event.target.value })} />
        <TextField label="Address 2" value={form.line2 ?? ""} onChange={(event) => set({ line2: event.target.value })} />
        <TextField label="ZIP Code" value={form.zip ?? ""} onChange={(event) => set({ zip: event.target.value })} />
        <TextField label="City" value={form.city ?? ""} onChange={(event) => set({ city: event.target.value })} />
        <SelectField label="State" placeholder="Select" options={US_STATES.map(([code, name]) => ({ value: code, label: name }))} value={form.state ?? ""} onChange={(event) => set({ state: event.target.value })} />
        <TextField label="County" value={form.county ?? ""} onChange={(event) => set({ county: event.target.value })} />
        <SelectField label="Timezone" placeholder="Select" options={lists.optionsOf("time_zone")} value={form.time_zone ?? ""} onChange={(event) => set({ time_zone: event.target.value })} />
      </FormGrid>
      <TextArea label="Notes" rows={2} value={form.notes ?? ""} onChange={(event) => set({ notes: event.target.value })} />
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

function Addresses({ addresses, onChange, canChange }: { addresses: ContactAddressModel[]; onChange: (next: ContactAddressModel[]) => void; canChange: boolean }) {
  const lists = usePatientLists();
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const shown = addresses.map((address, index) => ({ address, index })).filter(({ address }) => (showInactive ? address.active === false : address.active !== false));
  return (
    <section className="pt-section" aria-label="Addresses">
      <div className="pt-section-head">
        <span>Addresses</span>
        <span className="pt-space" />
        <button type="button" className="po-link" onClick={() => setShowInactive(!showInactive)}>
          {showInactive ? "Show Active" : "Show Inactive"}
        </button>
        {canChange ? (
          <button type="button" className="cc-icon-button" aria-label="Add Address" title="Add Address" onClick={() => setEditing("new")}>
            <Plus size={16} aria-hidden />
          </button>
        ) : null}
      </div>
      <table className="pt-table">
        <thead>
          <tr>
            <th>No.</th>
            <th>Address Type</th>
            <th>Address</th>
            <th>County</th>
            <th>Notes</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {shown.length === 0 ? (
            <tr>
              <td colSpan={6}>No records found.</td>
            </tr>
          ) : null}
          {shown.map(({ address, index }, row) => (
            <tr key={index}>
              <td>{row + 1}</td>
              <td>{lists.labelOf("address_type", address.kind)}</td>
              <td>{[address.line1, address.line2, address.city, address.state, address.zip].filter(Boolean).join(", ")}</td>
              <td>{address.county}</td>
              <td>{address.notes}</td>
              <td>
                {canChange ? (
                  <>
                    <button type="button" className="cc-icon-button" title="Edit" aria-label="Edit" onClick={() => setEditing(index)}>
                      <Pencil size={14} aria-hidden />
                    </button>
                    <button
                      type="button"
                      className="cc-icon-button"
                      title={address.active === false ? "Activate" : "Inactivate"}
                      aria-label={address.active === false ? "Activate" : "Inactivate"}
                      onClick={() => onChange(addresses.map((item, at) => (at === index ? { ...item, active: item.active === false } : item)))}
                    >
                      <Power size={14} aria-hidden />
                    </button>
                  </>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {editing !== null ? (
        <AddressDialog
          value={editing === "new" ? EMPTY_ADDRESS : (addresses[editing] ?? EMPTY_ADDRESS)}
          onClose={() => setEditing(null)}
          onSave={(address) => {
            onChange(editing === "new" ? [...addresses, address] : addresses.map((item, at) => (at === editing ? address : item)));
            setEditing(null);
          }}
        />
      ) : null}
    </section>
  );
}

function AdditionalContactDialog({ contactId, onClose, onSaved }: { contactId: string; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = usePatientLists();
  const [form, setForm] = useState<ContactInput>(noContact);
  const [kind, setKind] = useState("");
  const [relationship, setRelationship] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");
  const set = (change: Partial<ContactInput>) => setForm((current) => ({ ...current, ...change }));
  const save = useMutation({
    mutationFn: async () => {
      const added = await addContact(tenant.id, form, true);
      if (!added.contact) throw new Error("The contact was not added.");
      return addLink(tenant.id, contactId, added.contact.id, kind, notes, relationship);
    },
    onSuccess: () => {
      toast.success("Additional contact saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Additional Contacts"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn"
            disabled={save.isPending}
            onClick={() => {
              if (!kind || !form.first_name.trim() || !form.last_name.trim()) {
                setError("Contact Type, First Name and Last Name are required.");
                return;
              }
              save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Contact Type" required placeholder="Select" options={lists.optionsOf("contact_link_kind")} value={kind} onChange={(event) => setKind(event.target.value)} />
        <SelectField label="Relationship" placeholder="Select" options={lists.optionsOf("contact_relationship")} value={relationship} onChange={(event) => setRelationship(event.target.value)} />
        <TextField label="First Name" required value={form.first_name} onChange={(event) => set({ first_name: event.target.value })} />
        <TextField label="Last Name" required value={form.last_name} onChange={(event) => set({ last_name: event.target.value })} />
        <TextField label="Mobile" value={form.mobile ?? ""} onChange={(event) => set({ mobile: digits(event.target.value) })} />
        <TextField label="Phone" value={form.phone ?? ""} onChange={(event) => set({ phone: digits(event.target.value) })} />
        <TextField label="Email" type="email" value={form.email ?? ""} onChange={(event) => set({ email: event.target.value })} />
      </FormGrid>
      <TextArea label="Notes" rows={2} value={notes} onChange={(event) => setNotes(event.target.value)} />
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

function AdditionalContacts({ contactId, canChange }: { contactId: string; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const lists = usePatientLists();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const key = ["classic", "po", "links", tenant.id, contactId];
  const links = useQuery({
    queryKey: key,
    retry: false,
    queryFn: async () => {
      const found = await fetchLinks(tenant.id, contactId);
      const people = await Promise.all(found.map((link) => fetchContact(tenant.id, link.linked_contact_id).catch(() => null)));
      return found.map((link, index) => ({ link, person: people[index] as Contact | null }));
    },
  });
  const remove = useMutation({
    mutationFn: (linkId: string) => removeLink(tenant.id, contactId, linkId),
    onSuccess: () => {
      toast.success("Additional contact removed successfully.");
      void client.invalidateQueries({ queryKey: key });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <section className="pt-section" aria-label="Additional Contacts">
      <div className="pt-section-head">
        <span>Additional Contacts</span>
        <span className="pt-space" />
        {canChange ? (
          <button type="button" className="cc-icon-button" aria-label="Add Additional Contact" title="Add Additional Contact" onClick={() => setAdding(true)}>
            <Plus size={16} aria-hidden />
          </button>
        ) : null}
      </div>
      <LoadState loading={links.isPending} error={links.error}>
        <table className="pt-table">
          <thead>
            <tr>
              <th>No.</th>
              <th>Contact Type</th>
              <th>Relationship</th>
              <th>First Name </th>
              <th>Last Name</th>
              <th>Mobile</th>
              <th>Email</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {links.data?.length === 0 ? (
              <tr>
                <td colSpan={8}>No records found.</td>
              </tr>
            ) : null}
            {links.data?.map(({ link, person }, index) => (
              <tr key={link.id}>
                <td>{index + 1}</td>
                <td>{lists.labelOf("contact_link_kind", link.kind)}</td>
                <td>{lists.labelOf("contact_relationship", link.relationship)}</td>
                <td>{person?.first_name}</td>
                <td>{person?.last_name}</td>
                <td>{person?.mobile}</td>
                <td>{person?.email}</td>
                <td>
                  {canChange ? (
                    <button
                      type="button"
                      className="cc-icon-button"
                      title="Inactivate"
                      aria-label="Inactivate"
                      onClick={() => {
                        void confirm({ message: "Remove this additional contact?", danger: true }).then((yes) => {
                          if (yes) remove.mutate(link.id);
                        });
                      }}
                    >
                      <Power size={14} aria-hidden />
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </LoadState>
      {adding ? <AdditionalContactDialog contactId={contactId} onClose={() => setAdding(false)} onSaved={() => void client.invalidateQueries({ queryKey: key })} /> : null}
    </section>
  );
}

/** "Change Device Settings": the device settings of one of the patient's orders, as its order type asks for them. */
export function DeviceSettingsDialog({ contactId, onClose }: { contactId: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [orderId, setOrderId] = useState("");
  const [values, setValues] = useState<Record<string, string> | null>(null);
  const orders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, contactId, "device"],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId, limit: 100 }),
  });
  const settings = useQuery({
    queryKey: ["classic", "po", "device-settings", tenant.id, orderId],
    enabled: Boolean(orderId),
    retry: false,
    queryFn: () => fetchDeviceSettings(tenant.id, orderId),
  });
  const shown = values ?? settings.data?.values ?? {};
  const fields = (settings.data?.fields ?? []).filter((field) => field.active);
  const save = useMutation({
    mutationFn: () => saveDeviceSettings(tenant.id, orderId, shown),
    onSuccess: () => {
      toast.success("Device settings saved successfully.");
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Change Device Settings"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!orderId || fields.length === 0 || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Order"
          required
          placeholder="Select"
          options={(orders.data?.rows ?? []).map((order) => ({ value: order.id, label: `${order.number} ${order.order_type}` }))}
          value={orderId}
          onChange={(event) => {
            setOrderId(event.target.value);
            setValues(null);
          }}
        />
      </FormGrid>
      {orderId ? (
        <LoadState loading={settings.isPending} error={settings.error}>
          {fields.length === 0 ? <p className="pt-muted">This order type asks for no device settings.</p> : null}
          <FormGrid>
            {fields.map((field) =>
              field.kind === "choice" || field.kind === "yes_no" ? (
                <SelectField
                  key={field.key}
                  label={field.unit ? `${field.label} (${field.unit})` : field.label}
                  placeholder="Select"
                  options={(field.kind === "yes_no" ? ["Yes", "No"] : field.choices).map((choice) => ({ value: choice, label: choice }))}
                  value={shown[field.key] ?? ""}
                  onChange={(event) => setValues({ ...shown, [field.key]: event.target.value })}
                />
              ) : (
                <TextField
                  key={field.key}
                  label={field.unit ? `${field.label} (${field.unit})` : field.label}
                  type={field.kind === "number" ? "number" : "text"}
                  value={shown[field.key] ?? ""}
                  onChange={(event) => setValues({ ...shown, [field.key]: event.target.value })}
                />
              ),
            )}
          </FormGrid>
        </LoadState>
      ) : null}
    </Dialog>
  );
}

/** "Sync With Eligibility DB": asks the payer about each of the patient's policies in force. */
export async function syncEligibility(tenantId: string, contactId: string): Promise<number> {
  const policies = await fetchPolicies(tenantId, { contact_id: contactId, limit: 20 });
  const inForce = policies.rows.filter((policy) => policy.in_force);
  for (const policy of inForce) await runCheck(tenantId, { contact_id: contactId, policy_id: policy.id });
  return inForce.length;
}

export function PatientInfoTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const client = useQueryClient();
  const lists = usePatientLists();
  const contactLists = useContactLists();
  const branches = useBranchOptions();
  const doctors = useDoctors();
  const makers = useMakers();
  const people = usePeople();
  const [form, setForm] = useState<ContactInput>(() => inputOf(contact));
  const [active, setActive] = useState(contact.active);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sending, setSending] = useState(false);
  const [device, setDevice] = useState(false);
  const [alertKind, setAlertKind] = useState("");
  const [disease, setDisease] = useState("");
  const [allergy, setAllergy] = useState("");
  const set = (change: Partial<ContactInput>) => setForm((current) => ({ ...current, ...change }));

  const profile = useProfile(contact.id);
  const [medical, setMedical] = useState<PatientProfileInput | null>(null);
  const shownMedical: PatientProfileInput = useMemo(() => medical ?? profileInput(profile.data), [medical, profile.data]);
  const extra = shownMedical.extra as PatientExtras;
  const setProfile = (change: Partial<PatientProfileInput>) => setMedical({ ...shownMedical, ...change });
  const setExtra = (change: Partial<PatientExtras>) => setProfile({ extra: { ...extra, ...change } });
  const canProfile = !profile.isError && access.canWrite("contacts.patient_profile.change");

  const alerts = useQuery({ queryKey: ["classic", "po", "alerts", tenant.id, contact.id], retry: false, queryFn: () => fetchAlerts(tenant.id, contact.id) });
  const clinical = useQuery({ queryKey: ["classic", "po", "clinical", tenant.id, contact.id], retry: false, queryFn: () => fetchClinical(tenant.id, contact.id) });
  const onFile = (kind: "allergy" | "disease") =>
    (clinical.data ?? [])
      .filter((entry) => entry.kind === kind && entry.active)
      .map((entry) => entry.name)
      .join(", ");
  const activeAlerts = (alerts.data ?? []).filter((alert) => alert.active).map((alert) => alert.label);

  const save = useMutation({
    mutationFn: async () => {
      await saveContact(tenant.id, contact.id, form);
      if (active !== contact.active) await setContactActive(tenant.id, contact.id, active);
      if (medical && canProfile) await saveProfile(tenant.id, contact.id, medical);
      if (alertKind) await setAlert(tenant.id, contact.id, alertKind, alerts.data ?? []);
      if (disease) await addListed(tenant.id, contact.id, "disease", disease, contactLists.labelOf("disease", disease), clinical.data ?? []);
      if (allergy) await addListed(tenant.id, contact.id, "allergy", allergy, contactLists.labelOf("allergy", allergy), clinical.data ?? []);
    },
    onSuccess: () => {
      toast.success("Patient information saved successfully.");
      setMedical(null);
      setAlertKind("");
      setDisease("");
      setAllergy("");
      void client.invalidateQueries({ queryKey: ["classic", "po"] });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const sync = useMutation({
    mutationFn: () => syncEligibility(tenant.id, contact.id),
    onSuccess: (count) => {
      if (count === 0) toast.error("The patient has no insurance in force to check.");
      else toast.success(`Eligibility check sent for ${count} insurance${count === 1 ? "" : "s"}.`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const submit = () => {
    const problems = patientErrors(form);
    const ssnProblem = ssnError(extra.ssn ?? "");
    if (ssnProblem) problems.ssn = ssnProblem;
    setErrors(problems);
    if (Object.keys(problems).length) {
      toast.error("Please fill all required fields.");
      return;
    }
    save.mutate();
  };

  const canChange = access.canWrite("contacts.change");
  const number = (value: string) => (value === "" ? null : Number(value));

  return (
    <div>
      <section className="pt-section" aria-label="Patient Information">
        <div className="pt-section-head">
          <span>Patient Information</span>
          <span className="pt-space" />
          <PortalAccess contactId={contact.id} />
        </div>
        <FormGrid>
          <NameFields form={form} set={set} errors={errors} disabled={!canChange} />
          <SelectField label="Branch Office" placeholder="Select" disabled={!canChange} options={branches} value={form.branch_id ?? ""} onChange={(event) => set({ branch_id: event.target.value || null })} />
          <SelectField
            label="Status"
            disabled={!canChange}
            options={[
              { value: "active", label: "Active" },
              { value: "inactive", label: "Inactive" },
            ]}
            value={active ? "active" : "inactive"}
            onChange={(event) => setActive(event.target.value === "active")}
          />
          <SelectField label="Marital Status" placeholder="Select" disabled={!canChange} options={lists.optionsOf("marital_status")} value={form.marital_status ?? ""} onChange={(event) => set({ marital_status: event.target.value })} />
          <TextField label="Legacy ID" disabled={!canProfile} value={extra.legacy_ref ?? ""} onChange={(event) => setExtra({ legacy_ref: event.target.value })} />
          <SelectField
            label="Set Alert"
            placeholder="Select"
            disabled={!canChange}
            options={ALERT_OPTIONS}
            value={alertKind}
            hint={activeAlerts.length ? `Active: ${activeAlerts.join(", ")}` : undefined}
            onChange={(event) => setAlertKind(event.target.value)}
          />
          <SelectField
            label="Disease"
            placeholder="Select"
            disabled={!canProfile}
            options={contactLists.optionsOf("disease")}
            value={disease}
            hint={onFile("disease") ? `On file: ${onFile("disease")}` : undefined}
            onChange={(event) => setDisease(event.target.value)}
          />
          <SelectField label="Height (Feet)" placeholder="Select" disabled={!canProfile} options={FEET} value={shownMedical.height_ft === null || shownMedical.height_ft === undefined ? "" : String(shownMedical.height_ft)} onChange={(event) => setProfile({ height_ft: number(event.target.value) })} />
          <SelectField label="Height (Inches)" placeholder="Select" disabled={!canProfile} options={INCHES} value={shownMedical.height_in === null || shownMedical.height_in === undefined ? "" : String(shownMedical.height_in)} onChange={(event) => setProfile({ height_in: number(event.target.value) })} />
          <TextField label="Weight (LBS)" type="number" disabled={!canProfile} value={shownMedical.weight_lbs ?? ""} onChange={(event) => setProfile({ weight_lbs: number(event.target.value) })} />
          <TextField label="BMI" readOnly disabled value={bmiOf(shownMedical.height_ft, shownMedical.height_in, shownMedical.weight_lbs)} />
          <SelectField label="Manufacturer" placeholder="Select" disabled={!canProfile} options={makers} value={extra.compliance_maker ?? ""} onChange={(event) => setExtra({ compliance_maker: event.target.value })} />
          <SelectField label="Compliance Type" placeholder="Select" disabled={!canProfile} options={contactLists.optionsOf("compliance_type")} value={extra.compliance_type ?? ""} onChange={(event) => setExtra({ compliance_type: event.target.value })} />
          <DateField label="Compliance Setup Date" disabled={!canProfile} value={extra.compliance_setup_on ?? ""} onChange={(event) => setExtra({ compliance_setup_on: event.target.value })} />
          <SelectField label="Ordering Doctor" placeholder="Select" disabled={!canProfile} options={doctors.options} value={extra.ordering_doctor_id ?? ""} onChange={(event) => setExtra({ ordering_doctor_id: event.target.value || null })} />
          <SelectField label="Technician" placeholder="Select" disabled={!canProfile} options={people.options} value={extra.technician_id ?? ""} onChange={(event) => setExtra({ technician_id: event.target.value || null })} />
        </FormGrid>
        <div className="po-section-title">Contact Details</div>
        <ContactDetailFields form={form} set={set} errors={errors} disabled={!canChange} />
        <MainAddress form={form} set={set} disabled={!canChange} />
        <div className="po-section-title">Additional Details</div>
        <FormGrid>
          <SelectField label="Patient Group" placeholder="Select" disabled={!canProfile} options={contactLists.optionsOf("patient_group")} value={extra.patient_group ?? ""} onChange={(event) => setExtra({ patient_group: event.target.value })} />
          <SelectField
            label="Allergy"
            placeholder="Select"
            disabled={!canProfile}
            options={contactLists.optionsOf("allergy")}
            value={allergy}
            hint={onFile("allergy") ? `On file: ${onFile("allergy")}` : undefined}
            onChange={(event) => setAllergy(event.target.value)}
          />
          <TextField label="SSN" inputMode="numeric" autoComplete="off" disabled={!canProfile} value={ssnText(extra.ssn ?? "")} error={errors.ssn} onChange={(event) => setExtra({ ssn: event.target.value.replace(/\D/g, "").slice(0, 9) })} />
          <DateField label="DOD" disabled={!canProfile} value={shownMedical.death_date ?? ""} onChange={(event) => setProfile({ death_date: event.target.value })} />
          <SelectField label="Race" placeholder="Select" disabled={!canProfile} options={lists.optionsOf("race")} value={shownMedical.race ?? ""} onChange={(event) => setProfile({ race: event.target.value })} />
          <SelectField label="Ethnicity" placeholder="Select" disabled={!canProfile} options={lists.optionsOf("ethnicity")} value={shownMedical.ethnicity ?? ""} onChange={(event) => setProfile({ ethnicity: event.target.value })} />
          <TextField label="Custom" disabled={!canProfile} value={shownMedical.notes ?? ""} onChange={(event) => setProfile({ notes: event.target.value })} />
        </FormGrid>
        {profile.isError ? <p className="pt-muted">The medical details need the patient profile permission.</p> : null}
      </section>
      <Addresses addresses={form.addresses ?? []} canChange={canChange} onChange={(addresses) => set({ addresses })} />
      <AdditionalContacts contactId={contact.id} canChange={canChange} />
      <ConsentSection contactId={contact.id} canChange={canChange} />
      <div className="po-actions">
        <button type="button" className="cc-btn cc-btn-stroked" disabled={sync.isPending || !access.canWrite("coverage.eligibility.run")} onClick={() => sync.mutate()}>
          Sync With Eligibility DB
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" disabled={!access.canWrite("orders.medical.change")} onClick={() => setDevice(true)}>
          Change Device Settings
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setSending(true)}>
          Send Patient Portal Link
        </button>
        {canChange ? (
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        ) : null}
      </div>
      {sending ? <SendPortalLinkDialog contactId={contact.id} onClose={() => setSending(false)} /> : null}
      {device ? <DeviceSettingsDialog contactId={contact.id} onClose={() => setDevice(false)} /> : null}
    </div>
  );
}
