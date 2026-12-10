import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addContact, noContact, saveProfile, setContactActive, type Contact, type ContactInput } from "../../../../features/contacts/api";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DateField, Dialog, FormGrid, SelectField, TextField, useClassicAccess, useClassicToast } from "../../../components";
import { mdy } from "../shared/format";
import { usePeople } from "../shared/lookups";
import "../shared/po.css";
import { newOrderPath, patientErrors, patientPath, usePatientLists } from "./common";
import { addListed, ALERT_OPTIONS, NO_EXTRAS, profileInput, setAlert, ssnError, ssnText, useBranchOptions, useContactLists, useDoctors, useMakers, type PatientExtras } from "./extras";
import { ContactDetailFields, MainAddress, NameFields } from "./PatientFields";
import "./patients.css";

/**
 * The old "Add Patient" (patient quick add): the patient's name, birth date, gender and
 * contact details, then the address. When a patient with the same name and birth date is
 * already there, the old duplicate dialog lists them first ("Existing Patient found with
 * patient name and DOB"). "Save & Add Order" goes on to the new order for the patient.
 * Once the patient is added, the rest is saved on them: the status, the alert and the
 * condition chosen, and the details kept in the patient profile (SSN, legacy id and the
 * Clinical Information).
 */

/** Whether any detail kept in the patient profile was filled in. */
export function hasExtras(extra: PatientExtras): boolean {
  return Object.entries(extra).some(([key, value]) => key !== "screening" && value !== null && value !== undefined && value !== "");
}

export function DuplicatesDialog({ duplicates, onClose, onAddAnyway, busy }: { duplicates: Contact[]; onClose: () => void; onAddAnyway: () => void; busy: boolean }) {
  const lists = usePatientLists();
  return (
    <Dialog
      title="Existing Patient found with patient name and DOB"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={busy} onClick={onAddAnyway}>
            Add as New Patient
          </button>
        </>
      }
    >
      <table className="pt-table">
        <thead>
          <tr>
            <th>Patient Name</th>
            <th>DOB </th>
            <th>Gender</th>
            <th>Mobile</th>
            <th>City</th>
          </tr>
        </thead>
        <tbody>
          {duplicates.map((contact) => (
            <tr key={contact.id}>
              <td>
                <Link to={patientPath(contact.id)}>
                  {contact.last_name}, {contact.first_name}
                </Link>
              </td>
              <td>{mdy(contact.dob)}</td>
              <td>{lists.labelOf("gender", contact.gender)}</td>
              <td>{contact.mobile}</td>
              <td>{contact.city}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Dialog>
  );
}

export function PatientAddPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const navigate = useNavigate();
  const lists = usePatientLists();
  const [form, setForm] = useState<ContactInput>(noContact);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [duplicates, setDuplicates] = useState<Contact[] | null>(null);
  const [thenOrder, setThenOrder] = useState(false);
  const [active, setActive] = useState(true);
  const [alertKind, setAlertKind] = useState("");
  const [disease, setDisease] = useState("");
  const [extra, setExtraState] = useState<PatientExtras>(NO_EXTRAS);
  const contactLists = useContactLists();
  const branches = useBranchOptions();
  const doctors = useDoctors();
  const makers = useMakers();
  const people = usePeople();
  const set = (change: Partial<ContactInput>) => setForm((current) => ({ ...current, ...change }));
  const setExtra = (change: Partial<PatientExtras>) => setExtraState((current) => ({ ...current, ...change }));
  const canProfile = access.canWrite("contacts.patient_profile.change");

  /** Saves what goes on the new patient beside the contact; a refusal is reported, the patient stays added. */
  const saveRest = async (contactId: string) => {
    const failed: string[] = [];
    const attempt = async (what: string, run: () => Promise<unknown>) => {
      try {
        await run();
      } catch (caught) {
        failed.push(`${what}: ${messageOf(caught)}`);
      }
    };
    if (!active) await attempt("Status", () => setContactActive(tenant.id, contactId, false));
    if (canProfile && hasExtras(extra)) await attempt("Patient details", () => saveProfile(tenant.id, contactId, { ...profileInput(null), extra }));
    if (alertKind) await attempt("Alert", () => setAlert(tenant.id, contactId, alertKind));
    if (disease) await attempt("Disease", () => addListed(tenant.id, contactId, "disease", disease, contactLists.labelOf("disease", disease)));
    return failed;
  };

  const save = useMutation({
    mutationFn: async (allowDuplicate: boolean) => {
      const found = await addContact(tenant.id, form, allowDuplicate);
      const failed = found.contact ? await saveRest(found.contact.id) : [];
      return { found, failed };
    },
    onSuccess: ({ found, failed }) => {
      if (found.contact) {
        toast.success("Patient saved successfully.");
        if (failed.length) toast.error(failed.join(" "));
        void navigate(thenOrder ? newOrderPath(found.contact.id) : patientPath(found.contact.id));
        return;
      }
      setDuplicates(found.duplicates);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const submit = (orderNext: boolean) => {
    const problems = patientErrors(form);
    const ssnProblem = ssnError(extra.ssn ?? "");
    if (ssnProblem) problems.ssn = ssnProblem;
    setErrors(problems);
    if (Object.keys(problems).length) {
      toast.error("Please fill all required fields.");
      return;
    }
    setThenOrder(orderNext);
    save.mutate(false);
  };

  const canAdd = access.canWrite("contacts.change");

  return (
    <div>
      <section className="pt-section" aria-label="Patient Information">
        <div className="pt-section-head">Patient Information</div>
        <FormGrid>
          <NameFields form={form} set={set} errors={errors} middleLabel="MI" />
          <SelectField label="Branch Office" placeholder="Select" options={branches} value={form.branch_id ?? ""} onChange={(event) => set({ branch_id: event.target.value || null })} />
          <SelectField label="Set Alert" placeholder="Select" options={ALERT_OPTIONS} value={alertKind} onChange={(event) => setAlertKind(event.target.value)} />
          <TextField label="Legacy ID" disabled={!canProfile} value={extra.legacy_ref ?? ""} onChange={(event) => setExtra({ legacy_ref: event.target.value })} />
          <SelectField
            label="Status"
            options={[
              { value: "active", label: "Active" },
              { value: "inactive", label: "Inactive" },
            ]}
            value={active ? "active" : "inactive"}
            onChange={(event) => setActive(event.target.value === "active")}
          />
          <SelectField label="Marital Status" placeholder="Select" options={lists.optionsOf("marital_status")} value={form.marital_status ?? ""} onChange={(event) => set({ marital_status: event.target.value })} />
          <TextField label="SSN" inputMode="numeric" autoComplete="off" disabled={!canProfile} value={ssnText(extra.ssn ?? "")} error={errors.ssn} onChange={(event) => setExtra({ ssn: event.target.value.replace(/\D/g, "").slice(0, 9) })} />
          <SelectField label="Disease" placeholder="Select" disabled={!canProfile} options={contactLists.optionsOf("disease")} value={disease} onChange={(event) => setDisease(event.target.value)} />
        </FormGrid>
      </section>
      <section className="pt-section" aria-label="Contact Details">
        <div className="pt-section-head">Contact Details</div>
        <ContactDetailFields form={form} set={set} errors={errors} />
      </section>
      <section className="pt-section" aria-label="Address">
        <div className="pt-section-head">Address</div>
        <MainAddress form={form} set={set} />
      </section>
      <section className="pt-section" aria-label="Clinical Information">
        <div className="pt-section-head">Clinical Information</div>
        <FormGrid>
          <SelectField label="Manufacturer" placeholder="Select" disabled={!canProfile} options={makers} value={extra.compliance_maker ?? ""} onChange={(event) => setExtra({ compliance_maker: event.target.value })} />
          <SelectField label="Compliance Type" placeholder="Select" disabled={!canProfile} options={contactLists.optionsOf("compliance_type")} value={extra.compliance_type ?? ""} onChange={(event) => setExtra({ compliance_type: event.target.value })} />
          <DateField label="Compliance Setup Date" disabled={!canProfile} value={extra.compliance_setup_on ?? ""} onChange={(event) => setExtra({ compliance_setup_on: event.target.value })} />
          <SelectField label="Ordering Doctor" placeholder="Select" disabled={!canProfile} options={doctors.options} value={extra.ordering_doctor_id ?? ""} onChange={(event) => setExtra({ ordering_doctor_id: event.target.value || null })} />
          <SelectField label="Technician" placeholder="Select" disabled={!canProfile} options={people.options} value={extra.technician_id ?? ""} onChange={(event) => setExtra({ technician_id: event.target.value || null })} />
        </FormGrid>
      </section>
      <div className="po-actions">
        <Checkbox label="Add an order after saving" checked={thenOrder} onChange={(event) => setThenOrder(event.target.checked)} />
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(-1)}>
          Cancel
        </button>
        {canAdd ? (
          <>
            <button type="button" className="cc-btn" disabled={save.isPending} onClick={() => submit(thenOrder)}>
              Save
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={save.isPending} onClick={() => submit(true)}>
              Save &amp; Add Order
            </button>
          </>
        ) : null}
      </div>
      {duplicates ? (
        <DuplicatesDialog
          duplicates={duplicates}
          busy={save.isPending}
          onClose={() => setDuplicates(null)}
          onAddAnyway={() => {
            setDuplicates(null);
            save.mutate(true);
          }}
        />
      ) : null}
    </div>
  );
}
