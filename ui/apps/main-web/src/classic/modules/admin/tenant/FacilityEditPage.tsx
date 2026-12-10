import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  addGroupPlace,
  addPlace,
  fetchGroups,
  fetchPeople,
  fetchPlace,
  fetchPlaceGroups,
  fetchPlacePeople,
  NO_PLACE_DETAILS,
  noPlace,
  placeInput,
  removeGroupPlace,
  removeLink,
  saveLink,
  savePlace,
  setPlaceActive,
  type Person,
  type Place,
  type PlaceDetails,
  type PlaceInput,
} from "../../../../features/directory/api";
import {
  AddressBlock,
  Card,
  DataGrid,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { ADMIN_BASE, GridButtons, activeLabel, useAdminAction, useTenantId } from "../shared";
import { HoursEditor, useDirectoryLists, useMemberChoices } from "./directoryParts";
import { groupsKey } from "./FacilityPage";

const placeKey = (tenantId: string, placeId: string) => ["classic", "admin", "facility", tenantId, placeId];

/**
 * The old Add / Edit Facility page: the "Facility" tab (Facility Management, Marketing
 * Representative, Doctor Information, Working Hours, Note) and the "CRM" tab. `:placeId` is
 * "new" for a new facility.
 */
export function FacilityEditPage() {
  const { placeId = "new" } = useParams();
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Facility"
        items={[
          { id: "facilityAdd", label: "Facility", content: <FacilityForm placeId={placeId} /> },
          { id: "crm", label: "CRM", content: <FacilityCrm placeId={placeId} />, hidden: placeId === "new" },
        ]}
      />
    </div>
  );
}

function FacilityForm({ placeId }: { placeId: string }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const members = useMemberChoices(tenantId);
  const isNew = placeId === "new";
  const key = placeKey(tenantId, placeId);
  const place = useQuery({ queryKey: key, enabled: !isNew, queryFn: () => fetchPlace(tenantId, placeId) });
  const groups = useQuery({ queryKey: [...groupsKey(tenantId), false], queryFn: () => fetchGroups(tenantId) });
  const placeGroupsKey = [...groupsKey(tenantId), "of-place", placeId];
  const placeGroups = useQuery({ queryKey: placeGroupsKey, enabled: !isNew, queryFn: () => fetchPlaceGroups(tenantId, placeId) });
  const [form, setForm] = useState<PlaceInput>(noPlace);
  const [details, setDetails] = useState<Required<PlaceDetails>>(NO_PLACE_DETAILS);
  const [group, setGroup] = useState("");
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (place.data) {
      setForm(placeInput(place.data));
      setDetails({ ...NO_PLACE_DETAILS, ...(place.data.details ?? {}) });
    }
  }, [place.data]);
  const savedGroup = placeGroups.data?.[0]?.id ?? "";
  useEffect(() => setGroup(savedGroup), [savedGroup]);
  const canChange = access.canWrite("directory.change");
  const disabled = !canChange;
  const set = (field: keyof PlaceInput) => (value: string) => setForm((before) => ({ ...before, [field]: value }));
  const setDetail = <K extends keyof PlaceDetails>(field: K, value: Required<PlaceDetails>[K]) => setDetails((before) => ({ ...before, [field]: value }));
  const back = () => navigate(`${ADMIN_BASE}/facility`);
  const active = place.data?.active ?? true;
  const groupOptions = [
    ...(groups.data ?? []).map((item) => ({ value: item.id, label: item.name })),
    ...(placeGroups.data ?? []).filter((item) => !(groups.data ?? []).some((other) => other.id === item.id)).map((item) => ({ value: item.id, label: item.name })),
  ];

  const save = async () => {
    if (!form.name.trim()) {
      setError("Facility Name is Required");
      return;
    }
    setError(undefined);
    const body: PlaceInput = { ...form, details };
    await action.run(
      async () => {
        const saved = isNew ? await addPlace(tenantId, body) : await savePlace(tenantId, placeId, body);
        if (group !== savedGroup) {
          if (savedGroup) await removeGroupPlace(tenantId, savedGroup, saved.id);
          if (group) await addGroupPlace(tenantId, group, saved.id);
        }
        return saved;
      },
      isNew ? "Facility added successfully." : "Facility updated successfully.",
      { refresh: [["classic", "admin", "facilities", tenantId], key, groupsKey(tenantId)], after: back },
    );
  };

  return (
    <LoadState loading={!isNew && place.isPending} error={place.error}>
      {!isNew ? (
        <GridButtons>
          <StatusChip status={activeLabel(active)} />
          {canChange ? (
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={action.busy}
              onClick={async () => {
                if (await confirm({ message: `${active ? "Deactivate" : "Activate"} this facility?`, danger: active }))
                  await action.run(() => setPlaceActive(tenantId, placeId, !active), "Facility updated successfully.", { refresh: [key] });
              }}
            >
              {active ? "Deactivate" : "Activate"}
            </button>
          ) : null}
        </GridButtons>
      ) : null}
      <Card title="Facility Management">
        <FormGrid>
          <TextField label="Facility Name" required value={form.name} error={error} disabled={disabled} onChange={(event) => set("name")(event.target.value)} />
          <SelectField label="Facility Group Name" placeholder="Search Facility Group" options={groupOptions} value={group} disabled={disabled} onChange={(event) => setGroup(event.target.value)} />
          <TextField label="Facility Type" value={form.kind} disabled={disabled} onChange={(event) => set("kind")(event.target.value)} />
          <TextField label="Commercial #" value={details.commercial_no} disabled={disabled} onChange={(event) => setDetail("commercial_no", event.target.value)} />
          <TextField label="NPI" placeholder="xxxxxxxxxx" value={form.npi} disabled={disabled} onChange={(event) => set("npi")(event.target.value)} />
          <TextField label="Location ID" value={details.location_id} disabled={disabled} onChange={(event) => setDetail("location_id", event.target.value)} />
          <TextField label="Custom field First" value={details.custom_first} disabled={disabled} onChange={(event) => setDetail("custom_first", event.target.value)} />
          <TextField label="Custom field Second" value={details.custom_second} disabled={disabled} onChange={(event) => setDetail("custom_second", event.target.value)} />
          <TextField label="Phone" value={form.phone} disabled={disabled} onChange={(event) => set("phone")(event.target.value)} />
          <TextField label="Mobile" value={details.mobile} disabled={disabled} onChange={(event) => setDetail("mobile", event.target.value)} />
          <TextField label="Fax" value={form.fax} disabled={disabled} onChange={(event) => set("fax")(event.target.value)} />
          <TextField label="Email" value={form.email ?? ""} disabled={disabled} onChange={(event) => set("email")(event.target.value)} />
        </FormGrid>
        <AddressBlock
          value={{ line1: form.line1 ?? "", line2: form.line2 ?? "", city: form.city ?? "", state: form.state ?? "", postal_code: form.zip ?? "" }}
          disabled={disabled}
          onChange={(next) => setForm((before) => ({ ...before, line1: next.line1, line2: next.line2, city: next.city, state: next.state, zip: next.postal_code }))}
        />
        <TextArea label="Note" placeholder="Note" value={form.notes} disabled={disabled} onChange={(event) => set("notes")(event.target.value)} />
      </Card>
      <Card title="Marketing Representative">
        <FormGrid>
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
      <Card title="Doctor Information">
        {isNew ? <p className="cc-field-hint">Save the facility first, then add its doctors.</p> : <FacilityDoctors placeId={placeId} canChange={canChange} />}
      </Card>
      <Card title="Working Hours">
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
  );
}

interface DoctorRow {
  person: Person;
  main: boolean;
}

/** The doctors who work at the facility (the directory's doctor-to-place links): added
 *  and taken off at once. */
function FacilityDoctors({ placeId, canChange }: { placeId: string; canChange: boolean }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [adding, setAdding] = useState("");
  const key = ["classic", "admin", "facility-doctors", tenantId, placeId];
  const linked = useQuery({ queryKey: key, queryFn: () => fetchPlacePeople(tenantId, placeId) });
  const doctors = useQuery({ queryKey: ["classic", "admin", "doctor-choices", tenantId], enabled: canChange, queryFn: () => fetchPeople(tenantId, { limit: 200 }) });
  const rows: DoctorRow[] = (linked.data ?? []).map((item) => ({ person: item.person, main: item.link.main }));
  const here = new Set(rows.map((row) => row.person.id));
  const columns: GridColumn<DoctorRow>[] = [
    { id: "name", header: "Doctor", value: (row) => row.person.label },
    { id: "npi", header: "NPI", value: (row) => row.person.npi },
    { id: "phone", header: "Phone", value: (row) => row.person.phone },
    { id: "main", header: "Primary Facility", value: (row) => (row.main ? "Yes" : "No") },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button type="button" className="ca-admin-link" disabled={action.busy} onClick={() => void action.run(() => removeLink(tenantId, row.person.id, placeId), "Doctor removed from the facility.", { refresh: [key] })}>
            Remove
          </button>
        ) : null,
    },
  ];
  return (
    <>
      {canChange ? (
        <GridButtons>
          <SelectField
            label="Add Doctor"
            placeholder="Select"
            options={(doctors.data?.rows ?? []).filter((person) => !here.has(person.id)).map((person) => ({ value: person.id, label: person.label }))}
            value={adding}
            onChange={(event) => setAdding(event.target.value)}
          />
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            disabled={!adding || action.busy}
            onClick={() =>
              void action.run(() => saveLink(tenantId, { person_id: adding, place_id: placeId, main: false, note: "" }), "Doctor added to the facility.", {
                refresh: [key],
                after: () => setAdding(""),
              })
            }
          >
            Add
          </button>
        </GridButtons>
      ) : null}
      <DataGrid label="Doctors at the facility" columns={columns} rows={rows} rowKey={(row) => row.person.id} defaultPageSize={10} loading={linked.isPending} />
    </>
  );
}

/** The old "CRM" tab of a facility: its sales fields, kept with the facility. */
function FacilityCrm({ placeId }: { placeId: string }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const lists = useDirectoryLists(tenantId);
  const key = placeKey(tenantId, placeId);
  const place = useQuery({ queryKey: key, queryFn: () => fetchPlace(tenantId, placeId) });
  const [details, setDetails] = useState<Required<PlaceDetails>>(NO_PLACE_DETAILS);
  const [probability, setProbability] = useState("");
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (place.data) {
      const saved = { ...NO_PLACE_DETAILS, ...(place.data.details ?? {}) };
      setDetails(saved);
      setProbability(saved.crm_probability === null ? "" : String(saved.crm_probability));
    }
  }, [place.data]);
  const canChange = access.canWrite("directory.change");
  const disabled = !canChange;
  const setDetail = <K extends keyof PlaceDetails>(field: K, value: Required<PlaceDetails>[K]) => setDetails((before) => ({ ...before, [field]: value }));

  const save = async (saved: Place) => {
    const text = probability.trim();
    const value = text === "" ? null : Number(text);
    if (value !== null && (!Number.isInteger(value) || value < 0 || value > 100)) {
      setError("Probability is a whole percentage, 0 to 100");
      return;
    }
    setError(undefined);
    await action.run(() => savePlace(tenantId, placeId, { ...placeInput(saved), details: { ...details, crm_probability: value } }), "Facility updated successfully.", {
      refresh: [key, ["classic", "admin", "facilities", tenantId]],
    });
  };

  return (
    <LoadState loading={place.isPending} error={place.error}>
      {place.data ? (
        <Card title="CRM">
          <FormGrid>
            <TextField label="Facility Name" value={place.data.name} readOnly />
            <TextField label="Probability" placeholder="0 - 100" value={probability} error={error} disabled={disabled} onChange={(event) => setProbability(event.target.value)} />
          </FormGrid>
          <TextArea label="Description" placeholder="Description" value={details.crm_description} disabled={disabled} onChange={(event) => setDetail("crm_description", event.target.value)} />
          <h3 className="ca-admin-section-title">Additional Fields</h3>
          <FormGrid>
            <SelectField label="Lead Source" placeholder="Select" options={lists.options("facility_lead_source")} value={details.lead_source} disabled={disabled} onChange={(event) => setDetail("lead_source", event.target.value)} />
            <SelectField label="Sales Stage" placeholder="Select" options={lists.options("facility_sales_stage")} value={details.sales_stage} disabled={disabled} onChange={(event) => setDetail("sales_stage", event.target.value)} />
            <TextField label="Next Step" value={details.next_step} disabled={disabled} onChange={(event) => setDetail("next_step", event.target.value)} />
          </FormGrid>
          {canChange ? (
            <div className="ca-admin-actions">
              <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save(place.data!)}>
                Save
              </button>
            </div>
          ) : null}
        </Card>
      ) : null}
    </LoadState>
  );
}
