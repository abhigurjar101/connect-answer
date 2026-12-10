import { useQueries, useQuery } from "@tanstack/react-query";
import { Filter } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";

import {
  ACCOUNT_STATUS,
  TIER,
  type Account,
} from "../../../../features/crm/api";
import {
  fetchGroupPlaces,
  fetchGroups,
  type Group,
  type Person,
  type Place,
} from "../../../../features/directory/api";
import { messageOf } from "../../../../lib/api";
import {
  DataGrid,
  FormGrid,
  SelectField,
  StatusChip,
  TextField,
  US_STATES,
  type GridColumn,
} from "../../../components";
import {
  CRM,
  NoData,
  Panel,
  phoneText,
  useAllAccounts,
  useDirectory,
  useMembers,
} from "../shared";

/** The Referral Source bucket (doctor or facility list) and Referral Source Search. A
 *  referral source is a CRM account over a directory person (doctor) or place (facility). */

export interface SourceRow {
  account: Account;
  record?: Person | Place;
}

const asPerson = (row: SourceRow) =>
  row.account.directory_kind === "person"
    ? (row.record as Person | undefined)
    : undefined;

function useSourceRows() {
  const accounts = useAllAccounts();
  const directory = useDirectory();
  const rows: SourceRow[] = (accounts.data?.rows ?? []).map((account) => ({
    account,
    record: directory.record(account),
  }));
  return { rows, loading: accounts.isPending, error: accounts.error };
}

/** The doctor list's columns, after the old doctor grid. */
function doctorColumns(
  name: (id: string | null | undefined) => string,
): GridColumn<SourceRow>[] {
  return [
    {
      id: "last",
      header: "Last Name",
      value: (row) => asPerson(row)?.last_name ?? row.account.name,
    },
    {
      id: "first",
      header: "First Name",
      value: (row) => asPerson(row)?.first_name ?? "",
    },
    { id: "npi", header: "NPI", value: (row) => row.record?.npi ?? "" },
    {
      id: "phone",
      header: "Phone #",
      value: (row) => phoneText(row.record?.phone),
    },
    {
      id: "line1",
      header: "Address 1",
      value: (row) => row.record?.line1 ?? "",
    },
    {
      id: "line2",
      header: "Address 2",
      value: (row) => row.record?.line2 ?? "",
      hidden: true,
    },
    { id: "city", header: "City", value: (row) => row.record?.city ?? "" },
    { id: "state", header: "State", value: (row) => row.record?.state ?? "" },
    { id: "zip", header: "Zip Code", value: (row) => row.record?.zip ?? "" },
    {
      id: "office",
      header: "Office / Facility Name",
      value: (row) => asPerson(row)?.practice_name ?? "",
    },
    {
      id: "rep",
      header: "Primary Marketing",
      value: (row) => name(row.account.owner_user_id),
    },
    statusColumn(),
  ];
}

function statusColumn(): GridColumn<SourceRow> {
  return {
    id: "status",
    header: "Status",
    width: 110,
    value: (row) => ACCOUNT_STATUS[row.account.status],
    cell: (row) => <StatusChip status={row.account.status} />,
    filter: {
      options: Object.values(ACCOUNT_STATUS).map((label) => ({
        value: label,
        label,
      })),
    },
  };
}

/** The facility list's columns, after the old facility grid. */
function facilityColumns(
  name: (id: string | null | undefined) => string,
  withKind = false,
): GridColumn<SourceRow>[] {
  return [
    statusColumn(),
    {
      id: "name",
      header: withKind ? "Referral Source" : "Facility Name",
      value: (row) => row.account.name,
    },
    ...(withKind
      ? [
          {
            id: "kind",
            header: "Type",
            value: (row: SourceRow) =>
              row.account.directory_kind === "person" ? "Doctor" : "Facility",
            filter: {
              options: [
                { value: "Doctor", label: "Doctor" },
                { value: "Facility", label: "Facility" },
              ],
            },
          } as GridColumn<SourceRow>,
        ]
      : [
          {
            id: "type",
            header: "Type",
            value: (row: SourceRow) =>
              row.account.directory_kind === "place"
                ? ((row.record as Place | undefined)?.kind ?? "")
                : "",
          } as GridColumn<SourceRow>,
        ]),
    {
      id: "rep",
      header: "Primary Marketing Rep",
      value: (row) => name(row.account.owner_user_id),
    },
    { id: "npi", header: "NPI", value: (row) => row.record?.npi ?? "" },
    {
      id: "phone",
      header: withKind ? "Phone" : "Facility Phone",
      value: (row) => phoneText(row.record?.phone),
    },
    {
      id: "tier",
      header: "Tier",
      value: (row) => TIER[row.account.tier] ?? row.account.tier,
      hidden: true,
    },
    {
      id: "territory",
      header: "Territory",
      value: (row) => row.account.territory,
      hidden: true,
    },
    {
      id: "city",
      header: withKind ? "City" : "Facility City",
      value: (row) => row.record?.city ?? "",
    },
    {
      id: "state",
      header: withKind ? "State" : "Facility State",
      value: (row) => row.record?.state ?? "",
    },
    {
      id: "zip",
      header: withKind ? "Zip" : "Facility Zip",
      value: (row) => row.record?.zip ?? "",
    },
  ];
}

export function ReferralSourceBucketPage() {
  const navigate = useNavigate();
  const members = useMembers();
  const { rows, loading, error } = useSourceRows();
  const [kind, setKind] = useState<"person" | "place">("person");
  const shown = rows.filter((row) => row.account.directory_kind === kind);
  return (
    <div className="cr-panel">
      <div
        className="cr-radios"
        role="radiogroup"
        aria-label="Referral source type"
      >
        <label>
          <input
            type="radio"
            name="source-kind"
            checked={kind === "person"}
            onChange={() => setKind("person")}
          />{" "}
          Doctor
        </label>
        <label>
          <input
            type="radio"
            name="source-kind"
            checked={kind === "place"}
            onChange={() => setKind("place")}
          />{" "}
          Facility
        </label>
      </div>
      <DataGrid
        label={kind === "person" ? "Doctors" : "Facilities"}
        columns={
          kind === "person"
            ? doctorColumns(members.name)
            : facilityColumns(members.name)
        }
        rows={shown}
        rowKey={(row) => row.account.id}
        loading={loading}
        error={error ? messageOf(error) : undefined}
        onRowClick={(row) => void navigate(`${CRM}/accounts/${row.account.id}`)}
        storageKey={`classic-crm-referral-${kind}`}
        exportName={kind === "person" ? "doctors" : "facilities"}
      />
    </div>
  );
}

interface SearchForm {
  facility: string;
  group: string;
  groupPhone: string;
  groupZip: string;
  groupCity: string;
  groupState: string;
  rep: string;
  doctor: string;
  facilityPhone: string;
  doctorPhone: string;
  zip: string;
  city: string;
  state: string;
}

const EMPTY: SearchForm = {
  facility: "",
  group: "",
  groupPhone: "",
  groupZip: "",
  groupCity: "",
  groupState: "",
  rep: "",
  doctor: "",
  facilityPhone: "",
  doctorPhone: "",
  zip: "",
  city: "",
  state: "",
};

const digits = (value: string | undefined) => (value ?? "").replace(/\D/g, "");

const GROUP_KEYS = [
  "group",
  "groupPhone",
  "groupZip",
  "groupCity",
  "groupState",
] as const;

/** Whether the form asks anything of the facility groups. */
const asksGroups = (form: SearchForm) =>
  GROUP_KEYS.some((key) => form[key].trim());

/** The groups the group name and phone allow (before the places are read). */
export function groupsAsked(groups: Group[], form: SearchForm): Group[] {
  return groups.filter(
    (group) =>
      (!form.group || group.id === form.group) &&
      (!form.groupPhone.trim() ||
        digits(group.details?.phone).includes(digits(form.groupPhone))),
  );
}

/** A group is where its places are: the group zip, city and state match when one of
 *  its places is there. */
export function groupPlaceIds(
  groups: { group: Group; places: Place[] }[],
  form: SearchForm,
): Set<string> {
  const has = (value: string | undefined, wanted: string) =>
    !wanted.trim() ||
    (value ?? "").toLowerCase().includes(wanted.trim().toLowerCase());
  const ids = new Set<string>();
  for (const { places } of groups) {
    const there = places.some(
      (place) =>
        has(place.zip, form.groupZip) &&
        has(place.city, form.groupCity) &&
        (!form.groupState || place.state === form.groupState),
    );
    if (there) for (const place of places) ids.add(place.id);
  }
  return ids;
}

/** Whether a referral source matches the search form. `inGroups` are the places of the
 *  facility groups asked for, when the form asks any. */
export function matches(
  row: SourceRow,
  form: SearchForm,
  inGroups?: Set<string>,
): boolean {
  const has = (value: string | undefined, wanted: string) =>
    !wanted.trim() ||
    (value ?? "").toLowerCase().includes(wanted.trim().toLowerCase());
  const place = row.account.directory_kind === "place";
  if (form.facility.trim() && !(place && has(row.account.name, form.facility)))
    return false;
  if (form.doctor.trim() && !(!place && has(row.account.name, form.doctor)))
    return false;
  if (form.rep && row.account.owner_user_id !== form.rep) return false;
  if (
    form.facilityPhone.trim() &&
    !(place && digits(row.record?.phone).includes(digits(form.facilityPhone)))
  )
    return false;
  if (
    form.doctorPhone.trim() &&
    !(!place && digits(row.record?.phone).includes(digits(form.doctorPhone)))
  )
    return false;
  if (form.zip.trim() && !(place && has(row.record?.zip, form.zip)))
    return false;
  if (form.city.trim() && !(place && has(row.record?.city, form.city)))
    return false;
  if (form.state && !(place && row.record?.state === form.state)) return false;
  if (inGroups && !(place && inGroups.has(row.account.directory_id)))
    return false;
  return true;
}

export function ReferralSourceSearchPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const members = useMembers();
  const { rows, loading, error } = useSourceRows();
  const [form, setForm] = useState<SearchForm>(EMPTY);
  const [more, setMore] = useState(false);
  const [searched, setSearched] = useState<SearchForm | null>(null);
  const set =
    (key: keyof SearchForm) => (event: { target: { value: string } }) =>
      setForm((state) => ({ ...state, [key]: event.target.value }));
  const any = Object.values(form).some((value) => value.trim());
  const groups = useQuery({
    queryKey: ["classic", "crm-reports", "facility-groups", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchGroups(tenant.id).catch(() => [] as Group[]),
  });
  const grouped = Boolean(searched && asksGroups(searched));
  const asked =
    searched && grouped ? groupsAsked(groups.data ?? [], searched) : [];
  const groupMembers = useQueries({
    queries: asked.map((group) => ({
      queryKey: ["classic", "crm-reports", "group-places", tenant.id, group.id],
      staleTime: 60_000,
      retry: false,
      queryFn: () => fetchGroupPlaces(tenant.id, group.id),
    })),
  });
  const groupsLoading =
    grouped &&
    (groups.isPending || groupMembers.some((query) => query.isPending));
  const inGroups =
    searched && grouped
      ? groupPlaceIds(
          asked.map((group, index) => ({
            group,
            places: groupMembers[index]?.data ?? [],
          })),
          searched,
        )
      : undefined;
  const groupKey = inGroups ? [...inGroups].sort().join(",") : "";
  const found = useMemo(
    () =>
      searched ? rows.filter((row) => matches(row, searched, inGroups)) : [],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rows, searched, groupKey],
  );
  const groupOptions = (groups.data ?? []).map((group) => ({
    value: group.id,
    label: group.name,
  }));
  const states = US_STATES.map(([value, label]) => ({ value, label }));

  return (
    <div>
      <form
        noValidate
        className="cr-panel"
        aria-label="Referral Source Search"
        onSubmit={(event) => {
          event.preventDefault();
          if (any) setSearched(form);
        }}
      >
        <FormGrid>
          <TextField
            label="Facility Name"
            value={form.facility}
            onChange={set("facility")}
          />
          <SelectField
            label="Facility Group Name"
            placeholder="Select"
            options={groupOptions}
            value={form.group}
            onChange={set("group")}
          />
          <SelectField
            label="Primary Marketing Rep"
            placeholder="Select"
            options={members.options}
            value={form.rep}
            onChange={set("rep")}
          />
          <TextField
            label="Doctor"
            value={form.doctor}
            onChange={set("doctor")}
          />
        </FormGrid>
        <button
          type="button"
          className="cr-link"
          aria-expanded={more}
          onClick={() => setMore((value) => !value)}
          title="More Criteria"
        >
          <Filter size={14} aria-hidden /> More Criteria
        </button>
        {more ? (
          <>
            <hr className="cr-divider" />
            <FormGrid>
              <TextField
                label="Facility Phone"
                inputMode="tel"
                value={form.facilityPhone}
                onChange={set("facilityPhone")}
              />
              <TextField
                label="Facility Group Phone"
                inputMode="tel"
                value={form.groupPhone}
                onChange={set("groupPhone")}
              />
              <TextField
                label="Doctor Phone"
                inputMode="tel"
                value={form.doctorPhone}
                onChange={set("doctorPhone")}
              />
              <TextField
                label="Facility Zip"
                value={form.zip}
                onChange={set("zip")}
              />
              <TextField
                label="Facility City"
                value={form.city}
                onChange={set("city")}
              />
              <SelectField
                label="Facility State"
                placeholder="Select"
                options={states}
                value={form.state}
                onChange={set("state")}
              />
              <TextField
                label="Facility Group Zip"
                value={form.groupZip}
                onChange={set("groupZip")}
              />
              <TextField
                label="Facility Group City"
                value={form.groupCity}
                onChange={set("groupCity")}
              />
              <SelectField
                label="Facility Group State"
                placeholder="Select"
                options={states}
                value={form.groupState}
                onChange={set("groupState")}
              />
            </FormGrid>
          </>
        ) : null}
        <div className="cr-filter-actions">
          <button
            type="submit"
            className="cc-btn cc-btn-accent"
            disabled={!any}
          >
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setForm(EMPTY);
              setSearched(null);
            }}
          >
            Clear
          </button>
        </div>
      </form>
      {searched ? (
        <Panel>
          <DataGrid
            label="Referral sources found"
            columns={facilityColumns(members.name, true)}
            rows={found}
            rowKey={(row) => row.account.id}
            loading={loading || groupsLoading}
            error={error ? messageOf(error) : undefined}
            onRowClick={(row) =>
              void navigate(`${CRM}/accounts/${row.account.id}`)
            }
            exportName="referral-sources"
          />
        </Panel>
      ) : (
        <NoData text="Select appropriate option to search referral sources." />
      )}
    </div>
  );
}
