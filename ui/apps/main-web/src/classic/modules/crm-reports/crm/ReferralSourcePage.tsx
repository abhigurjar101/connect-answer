import { getDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdGet } from "@connect/api-contracts";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, CirclePlus, UserRound } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  ACCOUNT_MOVES,
  ACCOUNT_STATUS,
  addAccount,
  fetchAccount,
  moveAccount,
  moveNeedsReason,
  saveAccount,
  TIER,
  type Account,
  type AccountStatus,
} from "../../../../features/crm/api";
import {
  addGroupPlace,
  addPerson,
  addPlace,
  DAYS,
  fetchGroups,
  fetchPerson,
  fetchPersonPlaces,
  fetchPlaceGroups,
  NO_PERSON_DETAILS,
  NO_PLACE_DETAILS,
  noPerson,
  noPlace,
  personInput,
  placeInput,
  removeGroupPlace,
  removeLink,
  saveLink,
  savePerson,
  savePlace,
  type Group,
  type Person,
  type PersonDetails,
  type PersonInput,
  type PlaceDetails,
  type Place,
  type PlaceInput,
  type WorkingSpan,
} from "../../../../features/directory/api";
import { messageOf } from "../../../../lib/api";
import {
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  US_STATES,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
} from "../../../components";
import {
  CRM,
  listChoices,
  phoneText,
  useDirectory,
  useLists,
  useMembers,
} from "../shared";
import { TaskGrid } from "./tasks";
import { OpportunityGrid } from "./TaskAndOpportunityPages";

/**
 * Referral Source management: the header card (doctor or facility facts), then the
 * Referral Source, Opportunity and Task tabs. A referral source is a CRM account over a
 * directory person (doctor) or place (facility); the Referral Source tab edits both.
 * Opened for an account (`accounts/:accountId`) or empty to add one
 * (`referralSourceManagement?type=doctor|facility`).
 */

type Kind = "person" | "place";

const STATES = US_STATES.map(([value, label]) => ({ value, label }));
const TIERS = Object.entries(TIER).map(([value, label]) => ({ value, label }));

/** A doctor's primary and secondary facility (directory links) and a facility's group. */
interface Relations {
  primary: string;
  secondary: string;
  group: string;
}

const NO_RELATIONS: Relations = { primary: "", secondary: "", group: "" };

/** The office or working hours: one opening a day, the old screen's way. More than one
 *  stretch on a day is kept as it was; the first is the one shown. */
function HoursField({
  label,
  value,
  onChange,
  disabled,
}: {
  label: string;
  value: WorkingSpan[];
  onChange: (next: WorkingSpan[]) => void;
  disabled: boolean;
}) {
  const first = (day: number) => value.find((span) => span.day === day);
  const setDay = (day: number, span: { opens: string; closes: string } | null) => {
    const others = value.filter((item) => item.day !== day);
    const rest = value.filter((item) => item.day === day).slice(1);
    onChange(
      [...others, ...(span ? [{ day, ...span }, ...rest] : [])].sort(
        (a, b) => a.day - b.day || a.opens.localeCompare(b.opens),
      ),
    );
  };
  return (
    <fieldset className="cr-hours" aria-label={label} disabled={disabled}>
      {DAYS.map((name, day) => {
        const span = first(day);
        return (
          <div key={name} className="cr-hours-day">
            <label>
              <input
                type="checkbox"
                checked={Boolean(span)}
                onChange={(event) =>
                  setDay(
                    day,
                    event.target.checked
                      ? { opens: "08:00", closes: "17:00" }
                      : null,
                  )
                }
              />{" "}
              {name}
            </label>
            {span ? (
              <>
                <input
                  type="time"
                  aria-label={`${name} opens`}
                  value={span.opens}
                  onChange={(event) =>
                    setDay(day, { opens: event.target.value, closes: span.closes })
                  }
                />
                <span>to</span>
                <input
                  type="time"
                  aria-label={`${name} closes`}
                  value={span.closes}
                  onChange={(event) =>
                    setDay(day, { opens: span.opens, closes: event.target.value })
                  }
                />
              </>
            ) : (
              <span className="cr-mail-item-time">Closed</span>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}

interface CrmFields {
  owner: string;
  territory: string;
  tier: string;
  status: AccountStatus;
  reason: string;
}

export function InfoHeader({
  kind,
  person,
  place,
}: {
  kind: Kind;
  person?: PersonInput;
  place?: PlaceInput;
}) {
  const facts: [string, string][] =
    kind === "person"
      ? [
          [
            "Doctor name",
            [person?.first_name, person?.last_name].filter(Boolean).join(" "),
          ],
          ["NPI", person?.npi ?? ""],
          ["Office Phone", phoneText(person?.phone)],
          ["Email", person?.email ?? ""],
          ["Fax", phoneText(person?.fax)],
        ]
      : [
          ["Facility name", place?.name ?? ""],
          ["NPI", place?.npi ?? ""],
          ["Phone", phoneText(place?.phone)],
          ["Fax", phoneText(place?.fax)],
        ];
  const shown = facts.filter(([, value]) => value);
  if (!shown.length) return null;
  return (
    <div className="cr-info" aria-label="Referral source">
      <span className="cr-info-icon">
        {kind === "person" ? (
          <UserRound size={24} aria-hidden />
        ) : (
          <Building2 size={24} aria-hidden />
        )}
      </span>
      <div className="cr-info-facts">
        {shown.map(([label, value]) => (
          <span key={label}>
            {label}: <b>{value}</b>
          </span>
        ))}
      </div>
    </div>
  );
}

function DoctorFields({
  value,
  onChange,
  disabled,
  legacyId,
  relations,
  onRelations,
}: {
  value: PersonInput;
  onChange: (next: PersonInput) => void;
  disabled: boolean;
  legacyId: string;
  relations: Relations;
  onRelations: (next: Relations) => void;
}) {
  const lists = useLists();
  const directory = useDirectory();
  const set =
    (key: keyof PersonInput) => (event: { target: { value: string } }) =>
      onChange({ ...value, [key]: event.target.value });
  const details = value.details ?? NO_PERSON_DETAILS;
  const detail =
    (key: keyof PersonDetails) => (event: { target: { value: string } }) =>
      onChange({ ...value, details: { ...details, [key]: event.target.value } });
  const facilities = directory.places
    .filter((place) => place.active)
    .map((place) => ({ value: place.id, label: place.name }));
  return (
    <>
      <h3 className="cr-section-title">Doctor Information</h3>
      <FormGrid>
        <SelectField
          label="Prefix"
          placeholder="Select"
          disabled={disabled}
          options={listChoices(lists, "doctor_prefix", details.prefix)}
          value={details.prefix}
          onChange={detail("prefix")}
        />
        <TextField
          label="First Name"
          required
          disabled={disabled}
          value={value.first_name}
          onChange={set("first_name")}
        />
        <TextField
          label="Last Name"
          required
          disabled={disabled}
          value={value.last_name}
          onChange={set("last_name")}
        />
        <TextField
          label="NPI"
          inputMode="numeric"
          maxLength={10}
          disabled={disabled}
          value={value.npi ?? ""}
          onChange={set("npi")}
        />
        <TextField
          label="Specialty"
          disabled={disabled}
          value={value.specialty ?? ""}
          onChange={set("specialty")}
        />
        <TextField
          label="Credential"
          disabled={disabled}
          value={value.credential ?? ""}
          onChange={set("credential")}
        />
        <TextField label="Legacy ID" value={legacyId} disabled />
        <SelectField
          label="Preferred Contact Method"
          placeholder="Select"
          disabled={disabled}
          options={listChoices(
            lists,
            "doctor_contact_preference",
            value.contact_preference,
          )}
          value={value.contact_preference ?? ""}
          onChange={set("contact_preference")}
        />
        <TextField
          label="Office Phone"
          inputMode="tel"
          disabled={disabled}
          value={value.phone ?? ""}
          onChange={set("phone")}
        />
        <TextField
          label="Mobile"
          inputMode="tel"
          disabled={disabled}
          value={details.mobile}
          onChange={detail("mobile")}
        />
        <TextField
          label="Email"
          type="email"
          disabled={disabled}
          value={value.email ?? ""}
          onChange={set("email")}
        />
        <TextField
          label="Fax"
          inputMode="tel"
          disabled={disabled}
          value={value.fax ?? ""}
          onChange={set("fax")}
        />
        <TextField
          label="Office / Facility Name"
          disabled={disabled}
          value={value.practice_name ?? ""}
          onChange={set("practice_name")}
        />
        <TextField
          label="Address 1"
          disabled={disabled}
          value={value.line1 ?? ""}
          onChange={set("line1")}
        />
        <TextField
          label="Address 2"
          disabled={disabled}
          value={value.line2 ?? ""}
          onChange={set("line2")}
        />
        <TextField
          label="City"
          disabled={disabled}
          value={value.city ?? ""}
          onChange={set("city")}
        />
        <SelectField
          label="State"
          placeholder="Select"
          disabled={disabled}
          options={STATES}
          value={value.state ?? ""}
          onChange={set("state")}
        />
        <TextField
          label="Zip Code"
          disabled={disabled}
          value={value.zip ?? ""}
          onChange={set("zip")}
        />
        <TextArea
          label="Physician Notes"
          rows={1}
          disabled={disabled}
          value={value.notes ?? ""}
          onChange={set("notes")}
        />
      </FormGrid>
      <h3 className="cr-section-title">Facility Information</h3>
      <FormGrid>
        <SelectField
          label="Primary Facility"
          placeholder="Select"
          disabled={disabled}
          options={facilities.filter(
            (option) => option.value !== relations.secondary,
          )}
          value={relations.primary}
          onChange={(event) =>
            onRelations({ ...relations, primary: event.target.value })
          }
        />
        <SelectField
          label="Secondary Facility"
          placeholder="Select"
          disabled={disabled}
          options={facilities.filter(
            (option) => option.value !== relations.primary,
          )}
          value={relations.secondary}
          onChange={(event) =>
            onRelations({ ...relations, secondary: event.target.value })
          }
        />
      </FormGrid>
      <h3 className="cr-section-title">Compliance</h3>
      <FormGrid>
        <SelectField
          label="Rule Group"
          placeholder="Select"
          disabled={disabled}
          options={listChoices(lists, "doctor_rule_group", details.rule_group)}
          value={details.rule_group}
          onChange={detail("rule_group")}
        />
      </FormGrid>
      <h3 className="cr-section-title">Medicaid Number</h3>
      <FormGrid>
        <SelectField
          label="Medicaid State"
          placeholder="Select"
          disabled={disabled}
          options={STATES}
          value={value.medicaid_state ?? ""}
          onChange={set("medicaid_state")}
        />
        <TextField
          label="Medicaid No"
          disabled={disabled}
          value={value.medicaid_id ?? ""}
          onChange={set("medicaid_id")}
        />
        <TextField
          label="Taxonomy Code"
          maxLength={10}
          disabled={disabled}
          value={details.medicaid_taxonomy}
          onChange={detail("medicaid_taxonomy")}
        />
      </FormGrid>
      <h3 className="cr-section-title">Office Hours</h3>
      <HoursField
        label="Office Hours"
        disabled={disabled}
        value={value.working_hours ?? []}
        onChange={(next) => onChange({ ...value, working_hours: next })}
      />
    </>
  );
}

function FacilityFields({
  value,
  onChange,
  disabled,
  relations,
  onRelations,
}: {
  value: PlaceInput;
  onChange: (next: PlaceInput) => void;
  disabled: boolean;
  relations: Relations;
  onRelations: (next: Relations) => void;
}) {
  const { tenant } = useWorkspace();
  const set =
    (key: keyof PlaceInput) => (event: { target: { value: string } }) =>
      onChange({ ...value, [key]: event.target.value });
  const details = value.details ?? NO_PLACE_DETAILS;
  const detail =
    (key: keyof PlaceDetails) => (event: { target: { value: string } }) =>
      onChange({ ...value, details: { ...details, [key]: event.target.value } });
  const groups = useQuery({
    queryKey: ["classic", "crm-reports", "facility-groups", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchGroups(tenant.id);
      } catch {
        return [] as Group[];
      }
    },
  });
  return (
    <>
      <h3 className="cr-section-title">Facility Management</h3>
      <FormGrid>
        <TextField
          label="Facility Name"
          required
          disabled={disabled}
          value={value.name}
          onChange={set("name")}
        />
        <SelectField
          label="Facility Group Name"
          placeholder="Select"
          disabled={disabled}
          options={(groups.data ?? [])
            .filter((group) => group.active || group.id === relations.group)
            .map((group) => ({ value: group.id, label: group.name }))}
          value={relations.group}
          onChange={(event) =>
            onRelations({ ...relations, group: event.target.value })
          }
        />
        <TextField
          label="Facility Type"
          disabled={disabled}
          value={value.kind ?? ""}
          onChange={set("kind")}
        />
        <TextField
          label="Commercial #"
          disabled={disabled}
          value={details.commercial_no}
          onChange={detail("commercial_no")}
        />
        <TextField
          label="NPI"
          inputMode="numeric"
          maxLength={10}
          disabled={disabled}
          value={value.npi ?? ""}
          onChange={set("npi")}
        />
        <TextField
          label="Location ID"
          disabled={disabled}
          value={details.location_id}
          onChange={detail("location_id")}
        />
        <TextField
          label="Phone"
          inputMode="tel"
          disabled={disabled}
          value={value.phone ?? ""}
          onChange={set("phone")}
        />
        <TextField
          label="Mobile"
          inputMode="tel"
          disabled={disabled}
          value={details.mobile}
          onChange={detail("mobile")}
        />
        <TextField
          label="Fax"
          inputMode="tel"
          disabled={disabled}
          value={value.fax ?? ""}
          onChange={set("fax")}
        />
        <TextField
          label="Email"
          type="email"
          disabled={disabled}
          value={value.email ?? ""}
          onChange={set("email")}
        />
        <TextField
          label="Address 1"
          disabled={disabled}
          value={value.line1 ?? ""}
          onChange={set("line1")}
        />
        <TextField
          label="Address 2"
          disabled={disabled}
          value={value.line2 ?? ""}
          onChange={set("line2")}
        />
        <TextField
          label="City"
          disabled={disabled}
          value={value.city ?? ""}
          onChange={set("city")}
        />
        <SelectField
          label="State"
          placeholder="Select"
          disabled={disabled}
          options={STATES}
          value={value.state ?? ""}
          onChange={set("state")}
        />
        <TextField
          label="Zip"
          disabled={disabled}
          value={value.zip ?? ""}
          onChange={set("zip")}
        />
        <TextArea
          label="Note"
          rows={1}
          disabled={disabled}
          value={value.notes ?? ""}
          onChange={set("notes")}
        />
      </FormGrid>
      <h3 className="cr-section-title">Working Hours</h3>
      <HoursField
        label="Working Hours"
        disabled={disabled}
        value={value.working_hours ?? []}
        onChange={(next) => onChange({ ...value, working_hours: next })}
      />
    </>
  );
}

/** The Referral Source tab: the directory record and the CRM fields, saved together. */
function SourceForm({
  kind,
  account,
  person,
  place,
  onPerson,
  onPlace,
  legacyId = "",
}: {
  kind: Kind;
  account?: Account;
  person: PersonInput;
  place: PlaceInput;
  onPerson: (next: PersonInput) => void;
  onPlace: (next: PlaceInput) => void;
  legacyId?: string;
}) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const client = useQueryClient();
  const toast = useClassicToast();
  const members = useMembers();
  const access = useClassicAccess();
  const canChange =
    access.canWrite("crm.change") && access.canWrite("directory.change");
  const [crm, setCrm] = useState<CrmFields>({
    owner: account?.owner_user_id ?? "",
    territory: account?.territory ?? "",
    tier: account?.tier ?? "b",
    status: account?.status ?? "prospect",
    reason: "",
  });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const loaded = useRelations(kind, account);
  const [relations, setRelations] = useState<Relations>(NO_RELATIONS);
  useEffect(() => {
    if (loaded.data) setRelations(loaded.data);
  }, [loaded.data]);
  const recordDetails: PersonDetails | PlaceDetails =
    kind === "person"
      ? ((person.details as PersonDetails | null | undefined) ?? NO_PERSON_DETAILS)
      : ((place.details as PlaceDetails | null | undefined) ?? NO_PLACE_DETAILS);
  const setRecordDetail = (key: "secondary_rep_user_id" | "additional_notes", text: string) => {
    const next = key === "secondary_rep_user_id" ? text || null : text;
    if (kind === "person")
      onPerson({
        ...person,
        details: { ...(person.details ?? NO_PERSON_DETAILS), [key]: next },
      });
    else
      onPlace({
        ...place,
        details: { ...(place.details ?? NO_PLACE_DETAILS), [key]: next },
      });
  };
  const moves = account
    ? [account.status, ...ACCOUNT_MOVES[account.status]]
    : ["prospect" as AccountStatus];
  const needsReason = Boolean(
    account &&
    crm.status !== account.status &&
    moveNeedsReason(account.status, crm.status),
  );

  const save = async () => {
    const missing =
      kind === "person"
        ? !person.first_name.trim()
          ? "First Name"
          : !person.last_name.trim()
            ? "Last Name"
            : ""
        : !place.name.trim()
          ? "Facility Name"
          : "";
    if (missing) {
      setError(`${missing} is required.`);
      return;
    }
    if (needsReason && !crm.reason.trim()) {
      setError("Reason is required.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (account) {
        if (kind === "person")
          await savePerson(tenant.id, account.directory_id, person);
        else await savePlace(tenant.id, account.directory_id, place);
        await saveRelations(
          tenant.id,
          kind,
          account.directory_id,
          loaded.data ?? NO_RELATIONS,
          relations,
        );
        await saveAccount(tenant.id, account.id, {
          owner_user_id: crm.owner || null,
          territory: crm.territory,
          tier: crm.tier as Account["tier"],
        });
        if (crm.status !== account.status)
          await moveAccount(tenant.id, account.id, crm.status, crm.reason);
        await client.invalidateQueries({
          queryKey: ["classic", "crm-reports"],
        });
        toast.success("Referral source updated successfully.");
      } else {
        const entry =
          kind === "person"
            ? await addPerson(tenant.id, person)
            : await addPlace(tenant.id, place);
        await saveRelations(
          tenant.id,
          kind,
          entry.id,
          NO_RELATIONS,
          relations,
        );
        const added = await addAccount(tenant.id, {
          directory_kind: kind,
          directory_id: entry.id,
          owner_user_id: crm.owner || null,
          territory: crm.territory,
          tier: crm.tier as Account["tier"],
        });
        await client.invalidateQueries({
          queryKey: ["classic", "crm-reports"],
        });
        toast.success("Referral source saved successfully.");
        void navigate(`${CRM}/accounts/${added.id}`);
      }
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      noValidate
      className="cr-panel"
      aria-label="Referral Source"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      {kind === "person" ? (
        <DoctorFields
          value={person}
          onChange={onPerson}
          disabled={!canChange}
          legacyId={legacyId}
          relations={relations}
          onRelations={setRelations}
        />
      ) : (
        <FacilityFields
          value={place}
          onChange={onPlace}
          disabled={!canChange}
          relations={relations}
          onRelations={setRelations}
        />
      )}
      <h3 className="cr-section-title">Marketing Representative</h3>
      <FormGrid>
        <SelectField
          label="Primary Marketing"
          placeholder="Select"
          disabled={!canChange}
          options={members.options}
          value={crm.owner}
          onChange={(event) => setCrm({ ...crm, owner: event.target.value })}
        />
        <SelectField
          label="Secondary Marketing"
          placeholder="Select"
          disabled={!canChange}
          options={members.options.filter(
            (option) => option.value !== crm.owner,
          )}
          value={recordDetails.secondary_rep_user_id ?? ""}
          onChange={(event) =>
            setRecordDetail("secondary_rep_user_id", event.target.value)
          }
        />
        <TextField
          label="Territory"
          disabled={!canChange}
          value={crm.territory}
          onChange={(event) =>
            setCrm({ ...crm, territory: event.target.value })
          }
        />
        <SelectField
          label="Tier"
          disabled={!canChange}
          options={TIERS}
          value={crm.tier}
          onChange={(event) => setCrm({ ...crm, tier: event.target.value })}
        />
        <SelectField
          label="Status"
          disabled={!canChange || !account}
          options={moves.map((status) => ({
            value: status,
            label: ACCOUNT_STATUS[status],
          }))}
          value={crm.status}
          onChange={(event) =>
            setCrm({ ...crm, status: event.target.value as AccountStatus })
          }
        />
        {needsReason ? (
          <TextArea
            label="Reason"
            required
            rows={1}
            value={crm.reason}
            onChange={(event) => setCrm({ ...crm, reason: event.target.value })}
          />
        ) : null}
      </FormGrid>
      <h3 className="cr-section-title">Note</h3>
      <FormGrid>
        <TextArea
          label="Additional Notes"
          rows={1}
          disabled={!canChange}
          value={recordDetails.additional_notes}
          onChange={(event) =>
            setRecordDetail("additional_notes", event.target.value)
          }
        />
      </FormGrid>
      {canChange ? (
        <div className="cr-footer-buttons">
          <button type="submit" className="cc-btn cr-btn-green" disabled={busy}>
            {account ? "Update" : "Save"}
          </button>
        </div>
      ) : null}
    </form>
  );
}

function ManagementTabs({
  kind,
  account,
  person,
  place,
  onPerson,
  onPlace,
  legacyId,
}: Parameters<typeof SourceForm>[0]) {
  const navigate = useNavigate();
  const access = useClassicAccess();
  const [tab, setTab] = useState("referralSource");
  const addTask = access.canWrite("workqueue.change") && account;
  const add =
    tab === "task" && addTask ? (
      <button
        type="button"
        className="cr-add-circle"
        title="Add Task"
        aria-label="Add Task"
        onClick={() =>
          void navigate(`${CRM}/task/addTask?account=${account.id}`)
        }
      >
        <CirclePlus size={26} aria-hidden />
      </button>
    ) : tab === "opportunity" && account && access.canWrite("crm.change") ? (
      <button
        type="button"
        className="cr-add-circle"
        title="Add Opportunity"
        aria-label="Add Opportunity"
        onClick={() =>
          void navigate(
            `${CRM}/opportunity/addOpportunity?account=${account.id}`,
          )
        }
      >
        <CirclePlus size={26} aria-hidden />
      </button>
    ) : null;
  return (
    <>
      <InfoHeader kind={kind} person={person} place={place} />
      <div className="cr-tab-row">
        <Tabs
          label="Referral source tabs"
          value={tab}
          onChange={setTab}
          items={[
            {
              id: "referralSource",
              label: "Referral Source",
              content: (
                <SourceForm
                  kind={kind}
                  account={account}
                  person={person}
                  place={place}
                  onPerson={onPerson}
                  onPlace={onPlace}
                  legacyId={legacyId}
                />
              ),
            },
            {
              id: "opportunity",
              label: "Opportunity",
              hidden: !account,
              content: account ? (
                <OpportunityGrid
                  label="Opportunity"
                  accountId={account.id}
                  completed
                />
              ) : null,
            },
            {
              id: "task",
              label: "Task",
              hidden: !account || !access.can("workqueue.see"),
              content: account ? (
                <Tabs
                  label="Task"
                  items={[
                    {
                      id: "open",
                      label: "Open Task",
                      content: (
                        <TaskGrid
                          view="all"
                          status="open"
                          accountId={account.id}
                          label="Open Task"
                        />
                      ),
                    },
                    {
                      id: "completed",
                      label: "Completed Task",
                      content: (
                        <TaskGrid
                          view="all"
                          status="done"
                          accountId={account.id}
                          label="Completed Task"
                        />
                      ),
                    },
                  ]}
                />
              ) : null,
            },
          ]}
        />
        {add}
      </div>
    </>
  );
}

/** `accounts/:accountId`: an existing referral source. */
export function ReferralSourcePage() {
  const { tenant } = useWorkspace();
  const { accountId = "" } = useParams();
  const account = useQuery({
    queryKey: ["classic", "crm-reports", "account", tenant.id, accountId],
    retry: false,
    queryFn: () => fetchAccount(tenant.id, accountId),
  });
  const kind: Kind =
    account.data?.directory_kind === "place" ? "place" : "person";
  const record = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "record",
      tenant.id,
      account.data?.directory_kind,
      account.data?.directory_id,
    ],
    enabled: Boolean(account.data),
    retry: false,
    queryFn: async (): Promise<{
      person?: PersonInput;
      place?: PlaceInput;
      legacyId: string;
    }> => {
      const found = account.data!;
      if (found.directory_kind === "person") {
        const doctor = (await fetchPerson(
          tenant.id,
          found.directory_id,
        )) as Person;
        return {
          person: {
            ...personInput(doctor),
            details: (doctor.details as PersonDetails | null | undefined) ?? NO_PERSON_DETAILS,
          },
          legacyId: doctor.legacy_id ?? "",
        };
      }
      const facility = (
        await getDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdGet(
          tenant.id,
          found.directory_id,
        )
      ) as Place;
      return {
        place: {
          ...placeInput(facility),
          details: (facility.details as PlaceDetails | null | undefined) ?? NO_PLACE_DETAILS,
        },
        legacyId: facility.legacy_id ?? "",
      };
    },
  });
  const [person, setPerson] = useState<PersonInput>(noPerson);
  const [place, setPlace] = useState<PlaceInput>(noPlace);
  useEffect(() => {
    if (record.data?.person) setPerson(record.data.person);
    if (record.data?.place) setPlace(record.data.place);
  }, [record.data]);
  const header = useMemo(
    () => (account.data ? { title: account.data.name } : {}),
    [account.data],
  );
  useClassicHeader(header);

  return (
    <LoadState
      loading={account.isPending || record.isPending}
      error={account.error ?? record.error}
      onRetry={() => void account.refetch()}
    >
      {account.data ? (
        <ManagementTabs
          key={account.data.id}
          kind={kind}
          account={account.data}
          person={person}
          place={place}
          onPerson={setPerson}
          onPlace={setPlace}
          legacyId={record.data?.legacyId ?? ""}
        />
      ) : null}
    </LoadState>
  );
}

/** `referralSourceManagement?type=doctor|facility`: a new referral source. */
export function NewReferralSourcePage() {
  const [params] = useSearchParams();
  const kind: Kind = params.get("type") === "facility" ? "place" : "person";
  const [person, setPerson] = useState<PersonInput>(noPerson);
  const [place, setPlace] = useState<PlaceInput>(noPlace);
  const header = useMemo(
    () => ({ title: kind === "person" ? "Add Doctor" : "Add Facility" }),
    [kind],
  );
  useClassicHeader(header);
  return (
    <ManagementTabs
      key={kind}
      kind={kind}
      person={person}
      place={place}
      onPerson={setPerson}
      onPlace={setPlace}
    />
  );
}

/** A doctor's primary and secondary facility, or a facility's group, as saved. */
function useRelations(kind: Kind, account?: Account) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "relations",
      tenant.id,
      kind,
      account?.directory_id ?? "",
    ],
    enabled: Boolean(account),
    retry: false,
    queryFn: async (): Promise<Relations> => {
      const id = account!.directory_id;
      if (kind === "person") {
        const links = await fetchPersonPlaces(tenant.id, id).catch(() => []);
        return {
          ...NO_RELATIONS,
          primary: links.find((row) => row.link.main)?.place.id ?? "",
          secondary: links.find((row) => !row.link.main)?.place.id ?? "",
        };
      }
      const groups = await fetchPlaceGroups(tenant.id, id).catch(
        () => [] as Group[],
      );
      return { ...NO_RELATIONS, group: groups[0]?.id ?? "" };
    },
  });
}

/** Save what changed of the doctor's facilities or the facility's group. */
async function saveRelations(
  tenantId: string,
  kind: Kind,
  recordId: string,
  had: Relations,
  want: Relations,
) {
  if (kind === "place") {
    if (had.group === want.group) return;
    if (had.group) await removeGroupPlace(tenantId, had.group, recordId);
    if (want.group) await addGroupPlace(tenantId, want.group, recordId);
    return;
  }
  const keep = new Set([want.primary, want.secondary].filter(Boolean));
  for (const old of [had.primary, had.secondary])
    if (old && !keep.has(old)) await removeLink(tenantId, recordId, old);
  if (want.primary && want.primary !== had.primary)
    await saveLink(tenantId, {
      person_id: recordId,
      place_id: want.primary,
      main: true,
      note: "",
    });
  if (want.secondary && want.secondary !== had.secondary)
    await saveLink(tenantId, {
      person_id: recordId,
      place_id: want.secondary,
      main: false,
      note: "",
    });
}
