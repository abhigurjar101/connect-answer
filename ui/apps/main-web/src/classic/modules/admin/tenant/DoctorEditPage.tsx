import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  addPerson,
  fetchPerson,
  fetchPersonPlaces,
  fetchPlaces,
  NO_PERSON_DETAILS,
  noPerson,
  personInput,
  removeLink,
  saveLink,
  savePerson,
  setPersonActive,
  type Person,
  type PersonDetails,
  type PersonInput,
} from "../../../../features/directory/api";
import { ExclusionPanel } from "../../../../features/directory/Exclusions";
import { addProMember, fetchProMembers, inviteProMember } from "../../../../features/portal/proApi";
import {
  AddressBlock,
  Card,
  Checkbox,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  US_STATES,
  useClassicAccess,
  useConfirm,
} from "../../../components";
import "../admin.css";
import { ADMIN_BASE, GridButtons, activeLabel, useAdminAction, useTenantId } from "../shared";
import { NpiRegistrySearch } from "./DoctorPage";
import { HoursEditor, useDirectoryLists, useMemberChoices } from "./directoryParts";

const STATE_OPTIONS = US_STATES.map(([value, label]) => ({ value, label }));

/** The doctor's main place (the old "Primary Facility") and one other (the "Secondary
 *  Facility"), from the directory's doctor-to-place links. */
interface Facilities {
  primary: string;
  secondary: string;
}

const NO_FACILITIES: Facilities = { primary: "", secondary: "" };

function facilitiesOf(links: { link: { main: boolean }; place: { id: string } }[] | undefined): Facilities {
  return {
    primary: links?.find((item) => item.link.main)?.place.id ?? "",
    secondary: links?.find((item) => !item.link.main)?.place.id ?? "",
  };
}

/** Make the links say what the two selects say: a facility no longer chosen is unlinked,
 *  the primary is the main link. Other links the doctor has stay as they are. */
async function saveFacilities(tenantId: string, personId: string, before: Facilities, after: Facilities) {
  const chosen = new Set([after.primary, after.secondary].filter(Boolean));
  for (const old of [before.primary, before.secondary]) if (old && !chosen.has(old)) await removeLink(tenantId, personId, old);
  if (after.primary && after.primary !== before.primary) await saveLink(tenantId, { person_id: personId, place_id: after.primary, main: true, note: "" });
  if (after.secondary && after.secondary !== before.secondary) await saveLink(tenantId, { person_id: personId, place_id: after.secondary, main: false, note: "" });
}

/**
 * The old Add / Edit Doctor page: Doctor Information, the address, the Facility /
 * Marketing Representative links, Compliance, Medicaid Number, Office Hours and Notes.
 * `:personId` is "new" for a new doctor.
 */
export function DoctorEditPage() {
  const { personId = "new" } = useParams();
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const lists = useDirectoryLists(tenantId);
  const members = useMemberChoices(tenantId);
  const isNew = personId === "new";
  const key = ["classic", "admin", "doctor", tenantId, personId];
  const person = useQuery({ queryKey: key, enabled: !isNew, queryFn: () => fetchPerson(tenantId, personId) });
  const linksKey = ["classic", "admin", "doctor-places", tenantId, personId];
  const links = useQuery({ queryKey: linksKey, enabled: !isNew, queryFn: () => fetchPersonPlaces(tenantId, personId) });
  const places = useQuery({ queryKey: ["classic", "admin", "facility-choices", tenantId], queryFn: () => fetchPlaces(tenantId, { limit: 200 }) });
  const [form, setForm] = useState<PersonInput>(noPerson);
  const [details, setDetails] = useState<Required<PersonDetails>>(NO_PERSON_DETAILS);
  const [facilities, setFacilities] = useState<Facilities>(NO_FACILITIES);
  const [errors, setErrors] = useState<{ first_name?: string; last_name?: string; npi?: string; facility?: string }>({});
  const [npi, setNpi] = useState(false);
  useEffect(() => {
    if (person.data) {
      setForm(personInput(person.data));
      setDetails({ ...NO_PERSON_DETAILS, ...(person.data.details ?? {}) });
    }
  }, [person.data]);
  const savedFacilities = facilitiesOf(links.data);
  useEffect(() => {
    if (links.data) setFacilities(facilitiesOf(links.data));
  }, [links.data]);
  const canChange = access.canWrite("directory.change");
  const set = (field: keyof PersonInput) => (value: string) => setForm((before) => ({ ...before, [field]: value }));
  const setDetail = <K extends keyof PersonDetails>(field: K, value: Required<PersonDetails>[K]) => setDetails((before) => ({ ...before, [field]: value }));
  const back = () => navigate(`${ADMIN_BASE}/doctor`);

  const placeOptions = [
    ...(places.data?.rows ?? []).map((place) => ({ value: place.id, label: place.name })),
    ...(links.data ?? []).filter((item) => !(places.data?.rows ?? []).some((place) => place.id === item.place.id)).map((item) => ({ value: item.place.id, label: item.place.name })),
  ];

  const save = async () => {
    const found: typeof errors = {};
    if (!form.first_name.trim()) found.first_name = "First Name is Required";
    if (!form.last_name.trim()) found.last_name = "Last Name is Required";
    if (form.npi && !/^\d{10}$/.test(form.npi)) found.npi = "NPI must be 10 digits";
    if (facilities.primary && facilities.primary === facilities.secondary) found.facility = "Choose two different facilities";
    setErrors(found);
    if (Object.keys(found).length) return;
    const body: PersonInput = { ...form, details };
    await action.run(
      async () => {
        const saved = isNew ? await addPerson(tenantId, body) : await savePerson(tenantId, personId, body);
        await saveFacilities(tenantId, saved.id, isNew ? NO_FACILITIES : savedFacilities, facilities);
        return saved;
      },
      isNew ? "Doctor added successfully." : "Doctor updated successfully.",
      { refresh: [["classic", "admin", "doctors", tenantId], key, linksKey], after: back },
    );
  };

  const active = person.data?.active ?? true;
  const disabled = !canChange;

  return (
    <div className="ca-admin-page">
      <LoadState loading={!isNew && person.isPending} error={person.error}>
        <GridButtons>
          {!isNew ? <StatusChip status={activeLabel(active)} /> : null}
          {isNew ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setNpi(true)}>
              NPI Registry Search
            </button>
          ) : null}
          {!isNew && canChange ? (
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={action.busy}
              onClick={async () => {
                if (await confirm({ message: `${active ? "Deactivate" : "Activate"} this doctor?`, danger: active }))
                  await action.run(() => setPersonActive(tenantId, personId, !active), "Doctor updated successfully.", { refresh: [key] });
              }}
            >
              {active ? "Deactivate" : "Activate"}
            </button>
          ) : null}
          {!isNew && person.data ? <SendPortalLink person={person.data} /> : null}
        </GridButtons>
        <Card title="Doctor Information">
          <FormGrid>
            <SelectField label="Prefix" placeholder="Select" options={lists.options("doctor_prefix")} value={details.prefix} disabled={disabled} onChange={(event) => setDetail("prefix", event.target.value)} />
            <TextField label="First Name" required value={form.first_name} error={errors.first_name} disabled={disabled} onChange={(event) => set("first_name")(event.target.value)} />
            <TextField label="Middle Name" value={details.middle_name} disabled={disabled} onChange={(event) => setDetail("middle_name", event.target.value)} />
            <TextField label="Last Name" required value={form.last_name} error={errors.last_name} disabled={disabled} onChange={(event) => set("last_name")(event.target.value)} />
            <TextField label="NPI" placeholder="xxxxxxxxxx" value={form.npi} error={errors.npi} disabled={disabled} onChange={(event) => set("npi")(event.target.value)} />
            <TextField label="Specialty" value={form.specialty} disabled={disabled} onChange={(event) => set("specialty")(event.target.value)} />
            <TextField label="Credential" value={form.credential} disabled={disabled} onChange={(event) => set("credential")(event.target.value)} />
            <TextField label="Legacy ID" value={person.data?.legacy_id ?? ""} readOnly hint="Set when the doctor is loaded from the old system." />
            <SelectField
              label="Preferred Contact Method"
              placeholder="Select"
              options={lists.options("doctor_contact_preference")}
              value={form.contact_preference ?? ""}
              disabled={disabled}
              onChange={(event) => set("contact_preference")(event.target.value)}
            />
            <TextField label="Office Phone" value={form.phone} disabled={disabled} onChange={(event) => set("phone")(event.target.value)} />
            <TextField label="Mobile" value={details.mobile} disabled={disabled} onChange={(event) => setDetail("mobile", event.target.value)} />
            <TextField label="Email" value={form.email} disabled={disabled} onChange={(event) => set("email")(event.target.value)} />
            <TextField label="Fax" value={form.fax} disabled={disabled} onChange={(event) => set("fax")(event.target.value)} />
            <TextField label="Office / Facility Name" value={form.practice_name} disabled={disabled} onChange={(event) => set("practice_name")(event.target.value)} />
          </FormGrid>
          <AddressBlock
            value={{ line1: form.line1 ?? "", line2: form.line2 ?? "", city: form.city ?? "", state: form.state ?? "", postal_code: form.zip ?? "" }}
            disabled={disabled}
            onChange={(next) => setForm((before) => ({ ...before, line1: next.line1, line2: next.line2, city: next.city, state: next.state, zip: next.postal_code }))}
          />
          <TextArea label="Physician Notes" value={form.notes} disabled={disabled} onChange={(event) => set("notes")(event.target.value)} />
        </Card>
        <Card title="Facility Information">
          <FormGrid>
            <Checkbox label="Facility" checked={details.is_facility} disabled={disabled} onChange={(event) => setDetail("is_facility", event.target.checked)} />
            <Checkbox label="Marketing Representative" checked={details.is_marketing_rep} disabled={disabled} onChange={(event) => setDetail("is_marketing_rep", event.target.checked)} />
            <SelectField
              label="Primary Facility"
              placeholder="Select"
              options={placeOptions}
              value={facilities.primary}
              error={errors.facility}
              disabled={disabled}
              onChange={(event) => setFacilities((before) => ({ ...before, primary: event.target.value }))}
            />
            <SelectField
              label="Secondary Facility"
              placeholder="Select"
              options={placeOptions}
              value={facilities.secondary}
              disabled={disabled}
              onChange={(event) => setFacilities((before) => ({ ...before, secondary: event.target.value }))}
            />
            <SelectField
              label="Primary Marketing"
              placeholder="Select"
              options={members.options}
              value={form.rep_user_id ?? ""}
              disabled={disabled}
              onChange={(event) => setForm((before) => ({ ...before, rep_user_id: event.target.value || null }))}
            />
            <SelectField
              label="Secondary Marketing"
              placeholder="Select"
              options={members.options}
              value={details.secondary_rep_user_id ?? ""}
              disabled={disabled}
              onChange={(event) => setDetail("secondary_rep_user_id", event.target.value || null)}
            />
          </FormGrid>
        </Card>
        {!isNew ? (
          <ExclusionPanel
            tenantId={tenantId}
            personId={personId}
            hasNpi={Boolean(person.data?.npi)}
            canReview={canChange}
            buttonClass="cc-btn cc-btn-stroked"
            primaryClass="cc-btn"
            wrap={(body, actions) => (
              <Card title="Exclusion Lists" actions={actions}>
                {body}
              </Card>
            )}
          />
        ) : null}
        <Card title="Compliance">
          <FormGrid>
            <SelectField label="Rule Group" placeholder="Select" options={lists.options("doctor_rule_group")} value={details.rule_group} disabled={disabled} onChange={(event) => setDetail("rule_group", event.target.value)} />
          </FormGrid>
        </Card>
        <Card title="Medicaid Number">
          <FormGrid>
            <Checkbox label="Primary" checked={details.medicaid_primary} disabled={disabled} onChange={(event) => setDetail("medicaid_primary", event.target.checked)} />
            <SelectField label="State" placeholder="Select" options={STATE_OPTIONS} value={form.medicaid_state ?? ""} disabled={disabled} onChange={(event) => set("medicaid_state")(event.target.value)} />
            <TextField label="Medicaid No" value={form.medicaid_id ?? ""} disabled={disabled} onChange={(event) => set("medicaid_id")(event.target.value)} />
            <TextField label="Taxonomy Code" value={details.medicaid_taxonomy} disabled={disabled} onChange={(event) => setDetail("medicaid_taxonomy", event.target.value)} />
          </FormGrid>
        </Card>
        <Card title="Office Hours">
          <HoursEditor value={form.working_hours ?? []} disabled={disabled} onChange={(working_hours) => setForm((before) => ({ ...before, working_hours }))} />
        </Card>
        <Card title="Note">
          <TextArea label="Additional Notes" value={details.additional_notes} disabled={disabled} onChange={(event) => setDetail("additional_notes", event.target.value)} />
        </Card>
        {canChange ? (
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
              Save
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={back}>
              Cancel
            </button>
          </div>
        ) : null}
      </LoadState>
      {npi ? <NpiRegistrySearch onClose={() => setNpi(false)} onOpen={(id) => navigate(`${ADMIN_BASE}/doctor/${id}`)} /> : null}
    </div>
  );
}

/** "Send Doctor Portal Link": invites the doctor to the doctors' portal by email (or by
 *  text when there is only a mobile), adding them as a portal member first if they are not
 *  one yet. */
function SendPortalLink({ person }: { person: Person }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const mobile = person.details?.mobile ?? "";
  const send = () =>
    action.run(
      async () => {
        if (!person.email && !mobile) throw new Error("Add the doctor's email or mobile number first.");
        const found = await fetchProMembers(tenantId, "doctor");
        const member =
          found.members.find((item) => item.directory_id === person.id) ??
          (await addProMember(tenantId, {
            kind: "doctor",
            directory_id: person.id,
            name: [person.first_name, person.last_name].filter(Boolean).join(" "),
            email: person.email,
            mobile,
          }));
        await inviteProMember(tenantId, member.id, person.email ? "email" : "text");
      },
      "Doctor portal link sent successfully.",
      { refresh: [["classic", "admin", "pro-members", tenantId, "doctor"]] },
    );
  return (
    <button type="button" className="cc-btn cc-btn-stroked" disabled={action.busy} onClick={() => void send()}>
      Send Doctor Portal Link
    </button>
  );
}
