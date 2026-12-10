import { useMutation, useQuery } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addContact, fetchContacts, inputOf, noContact, saveContact, saveProfile, type Contact, type PatientProfile } from "../../../../features/contacts/api";
import { fetchAlerts, fetchClinical } from "../../../../features/contacts/recordApi";
import { readBase64, uploadDocument, UPLOAD_TYPES } from "../../../../features/documents/api";
import { fetchFacilities, type Facility } from "../../../../features/intake/api";
import { fetchQuestionSets, type Question } from "../../../../features/orders/orderTypesApi";
import { messageOf } from "../../../../lib/api";
import {
  DataGrid,
  DateField,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicToast,
  zipError,
  type GridColumn,
} from "../../../components";
import { lastFirst, mdy, money, phone } from "../shared/format";
import { useLists } from "../shared/lookups";
import { addListed, ALERT_OPTIONS, profileInput, setAlert, useContactLists, useProfile } from "../patients/extras";
import "../shared/po.css";
import "../documents/documents.css";

/**
 * The old Patient Registration dashboard: three steps. "Find a Location and Price"
 * (search facilities by name and zip, pick one or skip), "Register Patient" (find the
 * patient by mobile, then the patient's details) and "Upload Patient Documents". The new
 * API keeps the patient as a contact and the files as the contact's documents. The member
 * id, height and weight go in the patient profile; the EDD, the scheduling notes and the
 * screening answers in its `extra`; the alert and the allergy in the patient's alerts and
 * allergies. The screening questions are the client's question set with the key
 * `registration` (set up with the order types' question sets).
 */

/** The key of the client's question set the registration asks. */
export const REGISTRATION_SET = "registration";

const FEET = Array.from({ length: 8 }, (_, index) => ({ value: String(index + 1), label: String(index + 1) }));
const INCHES = Array.from({ length: 12 }, (_, index) => ({ value: String(index), label: String(index) }));

/** Facility location price as the old grid shows it. */
export const priceText = (cents: number | null | undefined) => (cents === null || cents === undefined ? "--" : money(cents));

const STEPS = ["Find a Location and Price", "Register Patient", "Upload Patient Documents"];

function Steps({ current }: { current: number }) {
  return (
    <ol className="po-steps" aria-label="Registration steps">
      {STEPS.map((label, index) => (
        <li key={label} className="po-step" data-active={index === current || undefined} data-done={index < current || undefined} aria-current={index === current ? "step" : undefined}>
          <span className="po-step-dot">{index < current ? <Check size={14} aria-hidden /> : index + 1}</span>
          {label}
        </li>
      ))}
    </ol>
  );
}

/* ---------- step 1 ---------- */

function SearchLocation({ chosen, onChoose, onNext }: { chosen: Facility | null; onChoose: (facility: Facility | null) => void; onNext: () => void }) {
  const { tenant } = useWorkspace();
  const [name, setName] = useState("");
  const [zip, setZip] = useState("");
  const [applied, setApplied] = useState<{ name: string; zip: string } | null>(null);
  const [zipProblem, setZipProblem] = useState("");
  const facilities = useQuery({
    queryKey: ["classic", "po", "reg-facilities", tenant.id, applied],
    enabled: Boolean(applied),
    retry: false,
    queryFn: () => fetchFacilities(tenant.id, { q: applied!.name || undefined, limit: 200 }),
  });
  const rows = (facilities.data?.facilities ?? []).filter((facility) => !applied?.zip || facility.zip.startsWith(applied.zip.slice(0, 5)));
  const columns: GridColumn<Facility>[] = [
    { id: "name", header: "Facility" },
    { id: "kind", header: "Type" },
    { id: "line1", header: "Address", value: (row) => [row.line1, row.line2].filter(Boolean).join(", ") },
    { id: "city", header: "City" },
    { id: "state", header: "State", width: 70 },
    { id: "zip", header: "Zip", width: 90 },
    { id: "phone", header: "Phone", value: (row) => phone(row.phone) },
    { id: "emergency", header: "Emergency Services", value: (row) => (row.emergency_services ? "Yes" : "No") },
    { id: "price", header: "Price", value: (row) => row.price_cents ?? -1, cell: (row) => priceText(row.price_cents), align: "right" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button
          type="button"
          className="cc-btn cc-btn-accent po-small"
          onClick={(event) => {
            event.stopPropagation();
            onChoose(row);
            onNext();
          }}
        >
          Select
        </button>
      ),
    },
  ];
  return (
    <section className="cc-card" aria-label="Find a Location and Price">
      <div className="cc-card-body">
        <h2 className="po-section-title">Find a Location and Price</h2>
        <p>Seach for convenient locations and pricing with no commitment.</p>
        <form
          className="po-toolbar"
          onSubmit={(event) => {
            event.preventDefault();
            const problem = zip ? zipError(zip) : "";
            setZipProblem(problem ?? "");
            if (!problem) setApplied({ name: name.trim(), zip: zip.trim() });
          }}
        >
          <TextField label="Facility" value={name} onChange={(event) => setName(event.target.value)} />
          <TextField label="Zip Code" placeholder="xxxxx-xxxx" value={zip} error={zipProblem || undefined} onChange={(event) => setZip(event.target.value)} />
          <button type="submit" className="cc-btn cc-btn-accent">
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setName("");
              setZip("");
              setApplied(null);
              setZipProblem("");
            }}
          >
            Clear
          </button>
        </form>
        {applied ? (
          <LoadState loading={facilities.isPending} error={facilities.error} onRetry={() => void facilities.refetch()}>
            <DataGrid label="Locations" columns={columns} rows={rows} rowKey={(row) => row.id} defaultPageSize={10} emptyText="No location found." />
          </LoadState>
        ) : null}
        <p className="cc-field-hint">The price is an estimate, subject to change depending on protocol review of the exam(s) ordered.</p>
        <p>
          Skip straight to registering your patient and upload the orders by{" "}
          <button
            type="button"
            className="po-link"
            onClick={() => {
              onChoose(null);
              onNext();
            }}
          >
            clicking here
          </button>
          .
        </p>
        {chosen ? (
          <p>
            You have selected <strong>{chosen.name}</strong> facility{chosen.price_cents !== null && chosen.price_cents !== undefined ? ` (estimated price ${priceText(chosen.price_cents)})` : ""}.
          </p>
        ) : null}
      </div>
    </section>
  );
}

/* ---------- step 2 ---------- */

function AvailablePatients({ mobile, onApply, onClose }: { mobile: string; onApply: (contact: Contact) => void; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const [picked, setPicked] = useState("");
  const found = useQuery({
    queryKey: ["classic", "po", "reg-mobile", tenant.id, mobile],
    retry: false,
    queryFn: () => fetchContacts(tenant.id, { q: mobile, limit: 25 }),
  });
  const rows = found.data?.rows ?? [];
  return (
    <Dialog
      title="Select Patient"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!picked}
            onClick={() => {
              const contact = rows.find((row) => row.id === picked);
              if (contact) onApply(contact);
            }}
          >
            Apply
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <LoadState loading={found.isPending} error={found.error}>
        {rows.length === 0 ? <p>No patient found with this mobile. Enter the patient&apos;s information to register a new patient.</p> : null}
        {rows.map((contact) => (
          <label key={contact.id} className="cc-check" style={{ display: "flex", marginBottom: 6 }}>
            <input type="radio" name="available-patient" checked={picked === contact.id} onChange={() => setPicked(contact.id)} />
            <span>
              <strong>{lastFirst(contact)}</strong> {contact.dob ? `DOB: ${mdy(contact.dob)}` : ""} {phone(contact.mobile || contact.phone)}
            </span>
          </label>
        ))}
      </LoadState>
    </Dialog>
  );
}

interface PatientDraft {
  first: string;
  last: string;
  dob: string;
  email: string;
  mobile: string;
}

/** What the registration keeps beside the contact. */
export interface RegistrationExtras {
  memberId: string;
  edd: string;
  notes: string;
  alert: string;
  allergy: string;
  heightFt: string;
  heightIn: string;
  weight: string;
  screening: Record<string, string>;
}

export const NO_REGISTRATION: RegistrationExtras = { memberId: "", edd: "", notes: "", alert: "", allergy: "", heightFt: "", heightIn: "", weight: "", screening: {} };

const numberOr = (text: string, kept: number | null | undefined) => (text === "" ? (kept ?? null) : Number(text));

/** The patient profile as saved after registration: what was typed over what was on file. */
export function registeredProfile(profile: PatientProfile | null | undefined, extras: RegistrationExtras) {
  const input = profileInput(profile);
  const extra = input.extra!;
  return {
    ...input,
    member_id: extras.memberId.trim(),
    height_ft: numberOr(extras.heightFt, input.height_ft),
    height_in: numberOr(extras.heightIn, input.height_in),
    weight_lbs: numberOr(extras.weight, input.weight_lbs),
    extra: {
      ...extra,
      expected_due_date: extras.edd || extra.expected_due_date,
      scheduling_notes: extras.notes.trim() || extra.scheduling_notes,
      screening: { ...(extra.screening ?? {}), ...Object.fromEntries(Object.entries(extras.screening).filter(([, value]) => value !== "")) },
    },
  };
}

/** One screening question as the old form asked it. */
function ScreeningField({ question, value, onChange }: { question: Question; value: string; onChange: (value: string) => void }) {
  if (question.kind === "yes_no")
    return (
      <SelectField
        label={question.text}
        placeholder="Select"
        options={[
          { value: "Yes", label: "Yes" },
          { value: "No", label: "No" },
        ]}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  if (question.kind === "choice")
    return <SelectField label={question.text} placeholder="Select" options={question.choices.map((choice) => ({ value: choice, label: choice }))} value={value} onChange={(event) => onChange(event.target.value)} />;
  if (question.kind === "date") return <DateField label={question.text} value={value} onChange={(event) => onChange(event.target.value)} />;
  return <TextField label={question.text} type={question.kind === "number" ? "number" : "text"} value={value} onChange={(event) => onChange(event.target.value)} />;
}

function ProviderPatientInformation({
  facility,
  contact,
  onBack,
  onSaved,
}: {
  facility: Facility | null;
  contact: Contact | null;
  onBack: () => void;
  onSaved: (contact: Contact) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [mobile, setMobile] = useState(contact?.mobile ?? "");
  const [looking, setLooking] = useState(false);
  const [existing, setExisting] = useState<Contact | null>(contact);
  const [draft, setDraft] = useState<PatientDraft>({
    first: contact?.first_name ?? "",
    last: contact?.last_name ?? "",
    dob: contact?.dob ?? "",
    email: contact?.email ?? "",
    mobile: contact?.mobile ?? "",
  });
  const [errors, setErrors] = useState<Partial<Record<keyof PatientDraft | "edd" | "weight", string>>>({});
  const [duplicates, setDuplicates] = useState<Contact[]>([]);
  const [extras, setExtras] = useState<RegistrationExtras>(NO_REGISTRATION);
  const setExtra = (change: Partial<RegistrationExtras>) => setExtras((current) => ({ ...current, ...change }));
  const contactLists = useContactLists();
  const profile = useProfile(existing?.id);
  const questions = useQuery({
    queryKey: ["classic", "po", "question-sets", tenant.id],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      try {
        return await fetchQuestionSets(tenant.id);
      } catch {
        return [];
      }
    },
  });
  const screening = (questions.data ?? []).find((set) => set.key === REGISTRATION_SET && set.active);

  /** Saves what goes on the patient beside the contact; a refusal is reported, the patient stays saved. */
  const saveRest = async (contactId: string, known: PatientProfile | null | undefined) => {
    const failed: string[] = [];
    const attempt = async (what: string, run: () => Promise<unknown>) => {
      try {
        await run();
      } catch (caught) {
        failed.push(`${what}: ${messageOf(caught)}`);
      }
    };
    const typed = extras.memberId.trim() || extras.edd || extras.notes.trim() || extras.heightFt || extras.heightIn || extras.weight || Object.values(extras.screening).some(Boolean);
    if (typed) await attempt("Patient details", () => saveProfile(tenant.id, contactId, registeredProfile(known, extras)));
    if (extras.alert) await attempt("Alert", async () => setAlert(tenant.id, contactId, extras.alert, await fetchAlerts(tenant.id, contactId).catch(() => [])));
    if (extras.allergy)
      await attempt("Allergy", async () =>
        addListed(tenant.id, contactId, "allergy", extras.allergy, contactLists.labelOf("allergy", extras.allergy), await fetchClinical(tenant.id, contactId).catch(() => [])),
      );
    return failed;
  };

  const save = useMutation({
    mutationFn: async (allowDuplicate: boolean) => {
      const base = existing ? inputOf(existing) : noContact;
      const body = { ...base, first_name: draft.first.trim(), last_name: draft.last.trim(), dob: draft.dob, email: draft.email.trim(), mobile: (draft.mobile || mobile).replace(/\D/g, "") };
      const result = existing ? { contact: await saveContact(tenant.id, existing.id, body), duplicates: [] as Contact[] } : await addContact(tenant.id, body, allowDuplicate);
      const failed = result.contact ? await saveRest(result.contact.id, existing ? profile.data : null) : [];
      return { ...result, failed };
    },
    onSuccess: (result) => {
      if (result.contact) {
        toast.success("Patient saved successfully.");
        if (result.failed.length) toast.error(result.failed.join(" "));
        onSaved(result.contact);
      } else {
        setDuplicates(result.duplicates);
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const next = () => {
    const found: Partial<Record<keyof PatientDraft | "edd" | "weight", string>> = {};
    if (!draft.first.trim()) found.first = "First Name is required.";
    if (!draft.last.trim()) found.last = "Last Name is required.";
    if (!draft.dob) found.dob = "Date of Birth is required.";
    if (draft.email && !/^\S+@\S+\.\S+$/.test(draft.email)) found.email = "Please enter a valid email.";
    if (extras.edd && draft.dob && extras.edd < draft.dob) found.edd = "Expected Due Date cannot be before the Date of Birth.";
    if (extras.weight && !(Number(extras.weight) > 0 && Number(extras.weight) < 1500)) found.weight = "Enter the weight in pounds.";
    setErrors(found);
    if (Object.keys(found).length === 0) save.mutate(false);
  };
  const set = (key: keyof PatientDraft, value: string) => setDraft((current) => ({ ...current, [key]: value }));

  return (
    <div className="po-reg">
      <aside className="po-reg-side">
        <h2>A friendly Medical Concierge will schedule the procedure.</h2>
        <p className="po-reg-sub">They Will Also:</p>
        <ul>
          <li>Answer any question the patient has about the exam</li>
          <li>Collect necessary screening question for the exam</li>
        </ul>
      </aside>
      <section className="cc-card" aria-label="Register Patient">
        <div className="cc-card-body">
          <p className="cc-alert" data-tone="info">
            {facility ? (
              <>
                You have selected <strong>{facility.name}</strong> facility.
              </>
            ) : (
              "You have skipped selection of the facility, default facility will be used to create the registration request."
            )}
          </p>
          <p>To verify we connect to the correct patient&apos;s account, please enter the patient&apos;s cell phone. </p>
          <div className="po-toolbar">
            <TextField label="Mobile" type="tel" value={mobile} onChange={(event) => setMobile(event.target.value)} />
            <button type="button" className="cc-btn cc-btn-accent" disabled={mobile.replace(/\D/g, "").length < 10} onClick={() => setLooking(true)}>
              Search
            </button>
          </div>
          <p className="po-section-title">Patient Information</p>
          <FormGrid>
            <TextField label="First Name" required value={draft.first} error={errors.first} onChange={(event) => set("first", event.target.value)} />
            <TextField label="Last Name" required value={draft.last} error={errors.last} onChange={(event) => set("last", event.target.value)} />
            <DateField label="Date of Birth" required max={new Date().toISOString().slice(0, 10)} value={draft.dob} error={errors.dob} onChange={(event) => set("dob", event.target.value)} />
            <TextField label="Email" type="email" value={draft.email} error={errors.email} onChange={(event) => set("email", event.target.value)} />
            <TextField label="Member ID" value={extras.memberId} onChange={(event) => setExtra({ memberId: event.target.value })} />
            <DateField label="Expected Due Date(EDD)" value={extras.edd} error={errors.edd} onChange={(event) => setExtra({ edd: event.target.value })} />
          </FormGrid>
          <TextArea label="Availability Notes / Scheduling Instructions" rows={2} maxLength={2000} value={extras.notes} onChange={(event) => setExtra({ notes: event.target.value })} />
          <p className="po-section-title">Information</p>
          {screening ? (
            <FormGrid>
              {screening.questions.map((question) => (
                <ScreeningField
                  key={question.key}
                  question={question}
                  value={extras.screening[question.key] ?? ""}
                  onChange={(value) => setExtra({ screening: { ...extras.screening, [question.key]: value } })}
                />
              ))}
            </FormGrid>
          ) : (
            <p className="cc-field-hint">No screening questions are set up. Staff add them as a question set with the key &quot;{REGISTRATION_SET}&quot; with the order types.</p>
          )}
          <p className="po-section-title">Additional Information</p>
          <FormGrid>
            <SelectField label="Set Alert" placeholder="Select" options={ALERT_OPTIONS} value={extras.alert} onChange={(event) => setExtra({ alert: event.target.value })} />
            <SelectField label="Allergy" placeholder="Select" options={contactLists.optionsOf("allergy")} value={extras.allergy} onChange={(event) => setExtra({ allergy: event.target.value })} />
            <SelectField label="Height (Feet)" placeholder="Select" options={FEET} value={extras.heightFt} onChange={(event) => setExtra({ heightFt: event.target.value })} />
            <SelectField label="Height (Inches)" placeholder="Select" options={INCHES} value={extras.heightIn} onChange={(event) => setExtra({ heightIn: event.target.value })} />
            <TextField label="Weight (LBS)" type="number" min={0} value={extras.weight} error={errors.weight} onChange={(event) => setExtra({ weight: event.target.value })} />
          </FormGrid>
          <div className="po-actions">
            <button type="button" className="cc-btn cc-btn-stroked" onClick={onBack}>
              Back
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={save.isPending} onClick={next}>
              Next
            </button>
          </div>
        </div>
      </section>
      {looking ? (
        <AvailablePatients
          mobile={mobile.replace(/\D/g, "")}
          onClose={() => setLooking(false)}
          onApply={(found) => {
            setExisting(found);
            setDraft({ first: found.first_name, last: found.last_name, dob: found.dob, email: found.email, mobile: found.mobile || mobile });
            setLooking(false);
          }}
        />
      ) : null}
      {duplicates.length ? (
        <Dialog
          title="Possible Duplicate Patient"
          onClose={() => setDuplicates([])}
          actions={
            <>
              <button
                type="button"
                className="cc-btn cc-btn-stroked"
                onClick={() => {
                  setDuplicates([]);
                  save.mutate(true);
                }}
              >
                Add Anyway
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDuplicates([])}>
                Cancel
              </button>
            </>
          }
        >
          <p>These patients look like the one you are adding. Use one of them, or add a new patient anyway.</p>
          <ul>
            {duplicates.map((found) => (
              <li key={found.id}>
                <button
                  type="button"
                  className="po-link"
                  onClick={() => {
                    setDuplicates([]);
                    onSaved(found);
                  }}
                >
                  {lastFirst(found)}
                </button>{" "}
                {found.dob ? `DOB: ${mdy(found.dob)}` : ""}
              </li>
            ))}
          </ul>
        </Dialog>
      ) : null}
    </div>
  );
}

/* ---------- step 3 ---------- */

function UploadPatientDocuments({ contact, onBack, onComplete }: { contact: Contact; onBack: () => void; onComplete: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const [kind, setKind] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState("");
  const upload = useMutation({
    mutationFn: async () => {
      for (const file of files) {
        await uploadDocument(tenant.id, {
          owner_type: "contact",
          owner_id: contact.id,
          kind,
          title: file.name,
          content_type: file.type || "application/pdf",
          data: await readBase64(file),
        });
      }
    },
    onSuccess: () => {
      toast.success("Patient registered successfully.");
      onComplete();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <div className="po-reg">
      <aside className="po-reg-side">
        <h2>Patient Documents</h2>
        <p className="po-reg-sub">Please upload if available:</p>
        <ul>
          <li>Order Document</li>
          <li>Health Benefits card</li>
          <li>Relevant supporting documentation</li>
        </ul>
        <p>
          <strong>Note: We will be unable to schedule the appointment until we have a valid order but can collect this from the patient if needed.</strong>
        </p>
      </aside>
      <section className="cc-card" aria-label="Upload Patient Documents">
        <div className="cc-card-body">
          <p>
            Patient: <Link to={`/classic/dashboard/user/patientManagement/${contact.id}`}>{lastFirst(contact)}</Link>
          </p>
          <SelectField
            label="Document Type"
            required={files.length > 0}
            placeholder="Select"
            options={lists.optionsOf("document_type")}
            value={kind}
            onChange={(event) => {
              setKind(event.target.value);
              setError("");
            }}
          />
          <FileUpload accept={UPLOAD_TYPES.join(",")} maxMb={25} onFiles={setFiles} />
          {files.length ? <p className="cc-field-hint">{files.map((file) => file.name).join(", ")}</p> : null}
          {error ? (
            <p className="cc-field-error" role="alert">
              {error}
            </p>
          ) : null}
          <div className="po-actions">
            <button type="button" className="cc-btn cc-btn-stroked" onClick={onBack}>
              Back
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-accent"
              disabled={upload.isPending}
              onClick={() => {
                if (files.length === 0) {
                  toast.success("Patient registered successfully.");
                  onComplete();
                } else if (!kind) setError("Document Type is required.");
                else upload.mutate();
              }}
            >
              Complete
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}

export function PatientRegistrationPage() {
  const [step, setStep] = useState(0);
  const [facility, setFacility] = useState<Facility | null>(null);
  const [contact, setContact] = useState<Contact | null>(null);
  const [round, setRound] = useState(0);
  return (
    <div key={round}>
      <Steps current={step} />
      {step === 0 ? <SearchLocation chosen={facility} onChoose={setFacility} onNext={() => setStep(1)} /> : null}
      {step === 1 ? (
        <ProviderPatientInformation
          facility={facility}
          contact={contact}
          onBack={() => setStep(0)}
          onSaved={(saved) => {
            setContact(saved);
            setStep(2);
          }}
        />
      ) : null}
      {step === 2 && contact ? (
        <UploadPatientDocuments
          contact={contact}
          onBack={() => setStep(1)}
          onComplete={() => {
            setFacility(null);
            setContact(null);
            setStep(0);
            setRound(round + 1);
          }}
        />
      ) : null}
    </div>
  );
}
