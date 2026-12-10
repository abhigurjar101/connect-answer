import { useMutation, useQuery } from "@tanstack/react-query";
import { Menu, Search, X } from "lucide-react";
import { useMemo, useState } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchSchedules, fetchVersion, fetchVersions, type Schedule } from "../../../features/billing/api";
import { addContact, fetchContacts, inputOf, nameOf, noContact, saveContact, saveProfile, type Contact } from "../../../features/contacts/api";
import { addAlert, addClinical, type AlertKind } from "../../../features/contacts/recordApi";
import { readBase64, UPLOAD_TYPES, uploadDocument } from "../../../features/documents/api";
import { fetchTypeLines } from "../../../features/orders/orderTypesApi";
import type { Branch } from "../../../features/workspace/api";
import { addNote } from "../../../features/workqueue/api";
import { messageOf } from "../../../lib/api";
import { DateField, Dialog, FileUpload, FormGrid, SelectField, TextArea, TextField, useClassicAccess, useClassicHeader, useClassicToast } from "../../components";
import { listLabel, listOptions, NoData, phoneText, Stepper, useBranches, useReferenceLists } from "./common";
import { ALERT_KINDS } from "./PatientInfoPanel";
import "./chatPortals.css";

/**
 * The old Care Navigator (`nurse-navigator`): a three-step registration a referring office
 * uses to send a patient in. 1. Find a Location and Price: the organization's branches
 * nearest the zip code, each with the self-pay price of the exam's default lines from the
 * default fee schedule. 2. Register Patient: find the patient by mobile, or add them.
 * 3. Upload the patient's documents.
 */

const ZIP = /^\d{5}(-\d{4})?$/;
const STEPS = ["Find a Location and Price", "Register Patient", "Upload Patient Documents"];

interface PatientForm {
  first_name: string;
  last_name: string;
  dob: string;
  email: string;
  mobile: string;
  notes: string;
  employer: string;
  member_id: string;
  payment: "" | "plan" | "patient" | "copay";
  alert: AlertKind | "";
  allergy: string;
  height_ft: string;
  height_in: string;
  weight: string;
}

const EMPTY: PatientForm = {
  first_name: "",
  last_name: "",
  dob: "",
  email: "",
  mobile: "",
  notes: "",
  employer: "",
  member_id: "",
  payment: "",
  alert: "",
  allergy: "",
  height_ft: "",
  height_in: "",
  weight: "",
};

export const PAYMENT: Record<Exclude<PatientForm["payment"], "">, string> = {
  plan: "100% Plan Responsibility",
  patient: "100% Patient Responsibility",
  copay: "Co-Pay",
};

/** The registration's extra answers, kept as one note on the patient. */
export function registrationNote(form: Pick<PatientForm, "notes" | "employer" | "member_id" | "payment">): string {
  return [
    form.notes.trim() ? `Availability Notes / Scheduling Instructions: ${form.notes.trim()}` : "",
    form.employer.trim() ? `Employer: ${form.employer.trim()}` : "",
    form.member_id.trim() ? `Member ID: ${form.member_id.trim()}` : "",
    form.payment ? `Payment Information: ${PAYMENT[form.payment]}` : "",
  ]
    .filter(Boolean)
    .join("\n");
}

export function CareNavigatorPage() {
  useClassicHeader(useMemo(() => ({ title: "Care Navigator Registration" }), []));
  const [step, setStep] = useState(0);
  const [round, setRound] = useState(0);
  const [patient, setPatient] = useState<Contact | null>(null);
  const [sidebar, setSidebar] = useState(true);

  const reset = () => {
    setStep(0);
    setPatient(null);
    setRound(round + 1);
  };

  return (
    <div className="cp-navigator">
      <div style={{ display: "flex", alignItems: "center" }}>
        <button type="button" className="cp-icon-btn" style={{ marginLeft: 8 }} aria-label={sidebar ? "Hide the side panel" : "Show the side panel"} onClick={() => setSidebar(!sidebar)}>
          <Menu size={18} aria-hidden />
        </button>
        <div style={{ flex: 1 }}>
          <Stepper steps={STEPS.map((label, index) => ({ label, done: index < step }))} current={step} />
        </div>
      </div>
      {step === 0 ? <FindLocation key={round} sidebar={sidebar} onSkip={() => setStep(1)} /> : null}
      {step === 1 ? (
        <RegisterPatient
          key={round}
          sidebar={sidebar}
          onBack={() => setStep(0)}
          onSaved={(saved) => {
            setPatient(saved);
            setStep(2);
          }}
        />
      ) : null}
      {step === 2 && patient ? <UploadDocuments sidebar={sidebar} patient={patient} onBack={() => setStep(1)} onDone={reset} /> : null}
      <a className="cp-help" href="/classic/product-tour">
        Help!
      </a>
    </div>
  );
}

function FindLocation({ sidebar, onSkip }: { sidebar: boolean; onSkip: () => void }) {
  const lists = useReferenceLists();
  const [exam, setExam] = useState("");
  const [address, setAddress] = useState("");
  const [zip, setZip] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [searched, setSearched] = useState(false);
  const search = () => {
    const found: Record<string, string> = {};
    if (!exam) found.exam = "Exam or CPT is Required";
    if (!zip) found.zip = "Zip Code is Required";
    else if (!ZIP.test(zip)) found.zip = "Please enter valid Zip Code xxxxx-xxxx";
    setErrors(found);
    if (!Object.keys(found).length) setSearched(true);
  };
  return (
    <div className="cp-split">
      {sidebar ? (
        <form
          className="cp-split-left"
          aria-label="Find a Location and Price"
          onSubmit={(event) => {
            event.preventDefault();
            search();
          }}
        >
          <h2>Find a Location and Price</h2>
          <div className="cp-split-body">
            <p style={{ fontWeight: 600 }}>Search for convenient locations and pricing with no commitment.</p>
            <SelectField
              label="Exam or CPT"
              required
              placeholder="Select"
              options={listOptions(lists, "order_type", "orders")}
              value={exam}
              error={errors.exam}
              onChange={(event) => setExam(event.target.value)}
            />
            <TextField label="Address" value={address} onChange={(event) => setAddress(event.target.value)} />
            <TextField label="Zip Code" required placeholder="xxxxx-xxxx" value={zip} error={errors.zip} onChange={(event) => setZip(event.target.value)} />
            <ul style={{ paddingLeft: 18 }}>
              <li>The price is an estimate, subject to change depending on protocol review of the exam(s) ordered.</li>
              <li style={{ margin: "8px 0" }}>All patient responsibility is collected at the time of scheduling.</li>
              <li>At this time, this pricing and locations tool can search for single exams only.</li>
            </ul>
            <div className="cp-filters-title" style={{ margin: "0 -12px" }}>
              If you need a price quote for multiple exams:
            </div>
            <ul style={{ paddingLeft: 18 }}>
              <li>
                Skip straight to registering your patient and upload the orders by{" "}
                <button type="button" className="cc-link" style={{ border: 0, background: "none", padding: 0, color: "var(--cc-blue)", fontWeight: 600, cursor: "pointer" }} onClick={onSkip}>
                  clicking here
                </button>
              </li>
              <li style={{ margin: "8px 0" }}>Contact our office to request a price quote.</li>
            </ul>
            <p style={{ fontWeight: 700 }}>Follow the prompts to register the patient so our staff can finalize an appointment.</p>
          </div>
          <div className="cp-filters-foot">
            <button type="submit" className="cc-btn cc-btn-accent">
              Search
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setExam("");
                setAddress("");
                setZip("");
                setErrors({});
                setSearched(false);
              }}
            >
              Clear
            </button>
          </div>
        </form>
      ) : null}
      <div className="cp-split-right">
        {searched ? (
          <LocationsAndPrices exam={exam} examLabel={listLabel(lists, "order_type", exam, "orders")} zip={zip} />
        ) : (
          <NoData text="Want to skip straight to registering your patient?">
            <button type="button" className="cc-btn cc-btn-accent" onClick={onSkip}>
              Skip
            </button>
            <span>and let our staff find the best price and location for their exam.</span>
          </NoData>
        )}
        {searched ? (
          <div className="cp-step-actions">
            <button type="button" className="cc-btn cc-btn-accent" onClick={onSkip}>
              Next
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** A branch near the zip code, and the exam's self-pay price there. */
export interface LocationPrice {
  branch: Branch;
  /** Null when the default schedule has no price for the exam's lines. */
  cents: number | null;
}

const zip5 = (value: string) => Number(value.replace(/\D/g, "").slice(0, 5)) || 0;

/** The branches with an address, the nearest zip code first. */
export function nearest(branches: Branch[], zip: string): Branch[] {
  const target = zip5(zip);
  return branches
    .filter((branch) => branch.active && branch.address.postal_code)
    .sort((a, b) => Math.abs(zip5(a.address.postal_code) - target) - Math.abs(zip5(b.address.postal_code) - target));
}

const money = (cents: number) => (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });

/** The default (self-pay) schedule's charge for each code, in the version in force today. */
async function chargesOf(tenantId: string, schedule: Schedule, today: string): Promise<Map<string, number>> {
  const versions = await fetchVersions(tenantId, schedule.id);
  const current = versions.filter((version) => !version.effective_from || version.effective_from <= today).sort((a, b) => b.number - a.number)[0];
  const charges = new Map<string, number>();
  if (!current) return charges;
  const found = await fetchVersion(tenantId, schedule.id, current.number);
  for (const line of found.lines) {
    if (line.starts_on && line.starts_on > today) continue;
    if (line.ends_on && line.ends_on < today) continue;
    if (line.rental_month_from && line.rental_month_from > 1) continue;
    if (!charges.has(line.code)) charges.set(line.code, line.charge_cents);
  }
  return charges;
}

function LocationsAndPrices({ exam, examLabel, zip }: { exam: string; examLabel: string; zip: string }) {
  const { tenant } = useWorkspace();
  const branches = useBranches();
  const places = nearest(branches, zip).slice(0, 10);
  const prices = useQuery({
    queryKey: ["classic", "navigator-prices", tenant.id, exam, places.map((branch) => branch.id)],
    enabled: places.length > 0,
    retry: false,
    queryFn: async (): Promise<LocationPrice[]> => {
      const today = new Date().toISOString().slice(0, 10);
      const [lines, schedules] = await Promise.all([fetchTypeLines(tenant.id, exam), fetchSchedules(tenant.id, { payer_id: "", limit: 100 })]);
      const defaults = schedules.rows.filter((schedule) => schedule.active && !schedule.payer_id);
      const cache = new Map<string, Promise<Map<string, number>>>();
      const charges = (schedule: Schedule) => {
        const known = cache.get(schedule.id) ?? chargesOf(tenant.id, schedule, today);
        cache.set(schedule.id, known);
        return known;
      };
      return Promise.all(
        places.map(async (branch) => {
          const schedule = defaults.find((item) => item.branch_id === branch.id) ?? defaults.find((item) => !item.branch_id && !item.region);
          const wanted = lines.filter((line) => !line.branch_id || line.branch_id === branch.id);
          if (!schedule || !wanted.length) return { branch, cents: null };
          const table = await charges(schedule);
          let cents = 0;
          for (const line of wanted) {
            const charge = table.get(line.code);
            if (charge === undefined) return { branch, cents: null };
            cents += charge * (line.quantity || 1);
          }
          return { branch, cents };
        }),
      );
    },
  });
  if (!places.length) return <NoData text="No location with an address is set up yet. Skip to registering the patient and our staff will find one." />;
  return (
    <section className="cp-split-body" aria-label="Locations and prices">
      <strong className="cp-title-text">
        {examLabel || exam} near {zip}
      </strong>
      {prices.isPending ? <p className="cc-loading">Loading…</p> : null}
      {prices.error ? <p role="alert">The prices could not be shown: {messageOf(prices.error)} The locations are below.</p> : null}
      <ul className="cp-doc-list">
        {places.map((branch) => {
          const price = prices.data?.find((item) => item.branch.id === branch.id);
          const address = [branch.address.line1, branch.address.city, [branch.address.state, branch.address.postal_code].filter(Boolean).join(" ")].filter(Boolean).join(", ");
          return (
            <li key={branch.id}>
              <span>
                <strong>{branch.name}</strong>
                <br />
                <small>
                  {address}
                  {branch.phone ? ` · ${phoneText(branch.phone)}` : ""}
                </small>
              </span>
              <span>{price ? (price.cents === null ? "Call for price" : money(price.cents)) : ""}</span>
            </li>
          );
        })}
      </ul>
      <p className="cc-field-hint">Self-pay estimate from the organization&apos;s default price list; the final price depends on protocol review.</p>
    </section>
  );
}

function RegisterPatient({ sidebar, onBack, onSaved }: { sidebar: boolean; onBack: () => void; onSaved: (contact: Contact) => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const canSave = useClassicAccess().canWrite("contacts.change");
  const [form, setForm] = useState<PatientForm>(EMPTY);
  const [existing, setExisting] = useState<Contact | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [choices, setChoices] = useState<Contact[] | null>(null);
  const set = (change: Partial<PatientForm>) => setForm({ ...form, ...change });

  const lookup = useMutation({
    mutationFn: () => fetchContacts(tenant.id, { q: form.mobile.replace(/\D/g, ""), limit: 10 }),
    onSuccess: (found) => setChoices(found.rows),
    onError: (error) => toast.error(messageOf(error)),
  });

  const use = (contact: Contact | null) => {
    setChoices(null);
    setExisting(contact);
    if (contact) {
      setForm({ ...form, first_name: contact.first_name, last_name: contact.last_name, dob: contact.dob, email: contact.email, mobile: contact.mobile || form.mobile });
    }
  };

  const save = useMutation({
    mutationFn: async (): Promise<Contact | null> => {
      const fields = { first_name: form.first_name.trim(), last_name: form.last_name.trim(), dob: form.dob, email: form.email.trim(), mobile: form.mobile.trim() };
      let contact: Contact;
      if (existing) {
        contact = await saveContact(tenant.id, existing.id, { ...inputOf(existing), ...fields });
      } else {
        const added = await addContact(tenant.id, { ...noContact, ...fields });
        if (!added.contact) {
          setChoices(added.duplicates);
          return null;
        }
        contact = added.contact;
      }
      const number = (value: string) => (value.trim() ? Number(value) : null);
      if (form.height_ft || form.height_in || form.weight) {
        await saveProfile(tenant.id, contact.id, { height_ft: number(form.height_ft), height_in: number(form.height_in), weight_lbs: number(form.weight) });
      }
      const note = registrationNote(form);
      if (note) await addNote(tenant.id, { record_type: "contact", record_id: contact.id, text: note });
      if (form.alert) await addAlert(tenant.id, contact.id, { kind: form.alert, text: "Set at Care Navigator registration", active: true });
      if (form.allergy.trim()) {
        await addClinical(tenant.id, contact.id, {
          kind: "allergy",
          name: form.allergy.trim(),
          code: "",
          reaction: "",
          severity: "",
          onset: "",
          note: "",
          alert: false,
          active: true,
        });
      }
      return contact;
    },
    onSuccess: (contact) => {
      if (contact) onSaved(contact);
      else toast.warning("This patient may already be registered. Pick them, or choose New Patient.");
    },
    onError: (error) => toast.error(messageOf(error)),
  });

  const next = () => {
    const found: Record<string, string> = {};
    if (!form.first_name.trim()) found.first_name = "First Name is Required";
    if (!form.last_name.trim()) found.last_name = "Last Name is Required";
    if (!form.dob) found.dob = "Date of Birth is Required";
    if (form.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email)) found.email = "Please enter valid Email";
    if (form.height_in && (Number(form.height_in) < 0 || Number(form.height_in) > 11)) found.height_in = "0 to 11";
    setErrors(found);
    if (!Object.keys(found).length) save.mutate();
  };

  return (
    <div className="cp-split">
      {sidebar ? (
        <div className="cp-split-left">
          <h2>Register Patient</h2>
          <div className="cp-split-body">
            <p style={{ fontWeight: 600 }}>A friendly care navigator will schedule the procedure.</p>
            <div className="cp-filters-title" style={{ margin: "0 -12px" }}>
              They Will Also:
            </div>
            <ul style={{ paddingLeft: 18 }}>
              <li>Answer any question the patient has about the exam</li>
              <li style={{ margin: "8px 0" }}>Collect necessary screening question for the exam</li>
              <li>Send the patient a voucher for service</li>
            </ul>
          </div>
        </div>
      ) : null}
      <div className="cp-split-right">
        <div className="cp-split-body">
          <p>To verify we connect to the correct patient&apos;s account, please enter the patient&apos;s cell phone.</p>
          <div style={{ display: "flex", alignItems: "flex-end", gap: 12, maxWidth: 480 }}>
            <TextField label="Mobile" value={form.mobile} onChange={(event) => set({ mobile: event.target.value })} />
            <button type="button" className="cc-btn cc-btn-accent" style={{ marginBottom: 12 }} disabled={form.mobile.replace(/\D/g, "").length < 10 || lookup.isPending} onClick={() => lookup.mutate()}>
              <Search size={14} aria-hidden /> Search
            </button>
          </div>
          {existing ? (
            <p className="cp-success-text">
              Registering for {nameOf(existing)} ({phoneText(existing.mobile)}).{" "}
              <button type="button" className="cp-icon-btn" aria-label="Use a new patient instead" onClick={() => setExisting(null)}>
                <X size={14} aria-hidden />
              </button>
            </p>
          ) : null}
          <strong className="cp-title-text">Patient Information</strong>
          <FormGrid>
            <TextField label="First Name" required value={form.first_name} error={errors.first_name} onChange={(event) => set({ first_name: event.target.value })} />
            <TextField label="Last Name" required value={form.last_name} error={errors.last_name} onChange={(event) => set({ last_name: event.target.value })} />
            <DateField label="Date of Birth" required value={form.dob} error={errors.dob} onChange={(event) => set({ dob: event.target.value })} />
            <TextField label="Email" type="email" value={form.email} error={errors.email} onChange={(event) => set({ email: event.target.value })} />
            <TextField label="Employer" maxLength={100} value={form.employer} onChange={(event) => set({ employer: event.target.value })} />
            <TextField label="Member ID" maxLength={40} value={form.member_id} onChange={(event) => set({ member_id: event.target.value })} />
          </FormGrid>
          <TextArea label="Availability Notes / Scheduling Instructions" rows={3} value={form.notes} onChange={(event) => set({ notes: event.target.value })} />
          <strong className="cp-title-text">Payment Information</strong>
          <div className="cp-radio-cards" role="radiogroup" aria-label="Payment Information">
            {(Object.keys(PAYMENT) as (keyof typeof PAYMENT)[]).map((key) => (
              <label key={key} className="cp-radio-card">
                <input type="radio" name="payment" checked={form.payment === key} onChange={() => set({ payment: key })} /> {PAYMENT[key]}
              </label>
            ))}
          </div>
          <strong className="cp-title-text">Additional Information</strong>
          <FormGrid>
            <SelectField label="Set Alert" placeholder="Select" options={ALERT_KINDS} value={form.alert} onChange={(event) => set({ alert: event.target.value as AlertKind | "" })} />
            <TextField label="Allergy" maxLength={200} value={form.allergy} onChange={(event) => set({ allergy: event.target.value })} />
            <TextField label="Height (Feet)" type="number" min={0} max={8} value={form.height_ft} onChange={(event) => set({ height_ft: event.target.value })} />
            <TextField label="Height (Inches)" type="number" min={0} max={11} value={form.height_in} error={errors.height_in} onChange={(event) => set({ height_in: event.target.value })} />
            <TextField label="Weight (LBS)" type="number" min={0} value={form.weight} onChange={(event) => set({ weight: event.target.value })} />
          </FormGrid>
        </div>
        <div className="cp-step-actions">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onBack}>
            Back
          </button>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!canSave || save.isPending} onClick={next}>
            Next
          </button>
        </div>
      </div>
      {choices ? (
        <Dialog
          title="Select Patient"
          onClose={() => setChoices(null)}
          actions={
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setChoices(null)}>
              Close
            </button>
          }
        >
          <PatientChoices choices={choices} onApply={use} />
        </Dialog>
      ) : null}
    </div>
  );
}

function PatientChoices({ choices, onApply }: { choices: Contact[]; onApply: (contact: Contact | null) => void }) {
  const [picked, setPicked] = useState("new");
  return (
    <div>
      <label className="cc-check" style={{ display: "flex", marginBottom: 12 }}>
        <input type="radio" name="choice" checked={picked === "new"} onChange={() => setPicked("new")} />
        <strong>New Patient</strong>
      </label>
      {choices.map((contact) => (
        <label key={contact.id} className="cc-check" style={{ display: "flex", marginBottom: 12 }}>
          <input type="radio" name="choice" checked={picked === contact.id} onChange={() => setPicked(contact.id)} />
          <span>
            {nameOf(contact)} {contact.dob ? `(${contact.dob})` : ""}
          </span>
        </label>
      ))}
      <button type="button" className="cc-btn cc-btn-accent" onClick={() => onApply(choices.find((contact) => contact.id === picked) ?? null)}>
        Apply
      </button>
    </div>
  );
}

function UploadDocuments({ sidebar, patient, onBack, onDone }: { sidebar: boolean; patient: Contact; onBack: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [files, setFiles] = useState<File[]>([]);
  const upload = useMutation({
    mutationFn: async () => {
      for (const file of files) {
        await uploadDocument(tenant.id, {
          owner_type: "contact",
          owner_id: patient.id,
          kind: "OT",
          title: file.name,
          content_type: file.type || "application/octet-stream",
          data: await readBase64(file),
        });
      }
    },
    onSuccess: () => {
      toast.success(`${nameOf(patient)} is registered. Our staff will finalize the appointment.`);
      onDone();
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  return (
    <div className="cp-split">
      {sidebar ? (
        <div className="cp-split-left">
          <h2>Patient Documents</h2>
          <div className="cp-split-body">
            <div className="cp-filters-title" style={{ margin: "0 -12px" }}>
              Please upload if available:
            </div>
            <ul style={{ paddingLeft: 18 }}>
              <li>Order Document</li>
              <li style={{ margin: "8px 0" }}>Health Benefits card</li>
              <li>Relevant supporting documentation</li>
            </ul>
            <p style={{ fontWeight: 700 }}>
              Note: We will be unable to schedule the appointment until we have a valid order but can collect this from the patient if needed.
            </p>
          </div>
        </div>
      ) : null}
      <div className="cp-split-right">
        <div className="cp-split-body">
          <FileUpload accept={UPLOAD_TYPES.join(",")} maxMb={25} onFiles={(chosen) => setFiles([...files, ...chosen])} />
          {files.length ? (
            <ul className="cp-doc-list" style={{ marginTop: 12 }}>
              {files.map((file) => (
                <li key={file.name}>
                  <span>
                    {file.name}
                  </span>
                  <button type="button" className="cp-icon-btn" aria-label={`Remove ${file.name}`} onClick={() => setFiles(files.filter((other) => other !== file))}>
                    <X size={14} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
        <div className="cp-step-actions">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onBack}>
            Back
          </button>
          <button type="button" className="cc-btn cc-btn-accent" disabled={upload.isPending} onClick={() => upload.mutate()}>
            Complete
          </button>
        </div>
      </div>
    </div>
  );
}
