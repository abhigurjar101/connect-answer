import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { addFromRegistry, fetchPeople, searchRegistry, type NpiResult, type NpiSearch, type Person } from "../../../../features/directory/api";
import { fetchProMembers } from "../../../../features/portal/proApi";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  SelectField,
  StatusChip,
  TextField,
  US_STATES,
  useClassicAccess,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import { messageOf } from "../../../../lib/api";
import "../admin.css";
import { ADMIN_BASE, GridButtons, activeLabel, useAdminAction, useTenantId } from "../shared";
import { useMemberChoices } from "./directoryParts";

/** Whether each doctor may sign in to the doctors' portal: "Yes", "Disabled" (a member
 *  switched off) or "No". Without access to the portal's members every doctor reads "". */
function usePortalAccess(tenantId: string) {
  const members = useQuery({
    queryKey: ["classic", "admin", "pro-members", tenantId, "doctor"],
    queryFn: () => fetchProMembers(tenantId, "doctor").catch(() => null),
    staleTime: 60_000,
  });
  const byDoctor = new Map((members.data?.members ?? []).map((member) => [member.directory_id, member]));
  return (personId: string) => {
    if (!members.data) return "";
    const member = byDoctor.get(personId);
    return member ? (member.enabled ? "Yes" : "Disabled") : "No";
  };
}

/**
 * The old "Doctor / Provider" list: Status, Last Name, First Name, Middle Name, NPI, Legacy
 * Id, Phone #, the address, Office / Facility Name, Primary Marketing and Portal Access.
 * The directory module keeps the doctors; the grid pages on the server and the column
 * filters search it. "Add Doctor" and a row open the doctor page.
 */
export function DoctorPage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const { query, onQueryChange } = useGridQuery();
  const [inactive, setInactive] = useState(false);
  const [npi, setNpi] = useState(false);
  const members = useMemberChoices(tenantId);
  const portal = usePortalAccess(tenantId);
  const q = Object.values(query.filters).filter(Boolean).join(" ").trim();
  const people = useQuery({
    queryKey: ["classic", "admin", "doctors", tenantId, q, inactive, query.offset, query.limit],
    queryFn: () => fetchPeople(tenantId, { q: q || undefined, inactive: inactive || undefined, limit: query.limit, offset: query.offset }),
  });
  const canChange = access.canWrite("directory.change");
  const open = (id: string) => navigate(`${ADMIN_BASE}/doctor/${id}`);

  const columns: GridColumn<Person>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active), cell: (row) => <StatusChip status={activeLabel(row.active)} />, filter: false, width: 110 },
    { id: "last_name", header: "Last Name" },
    { id: "first_name", header: "First Name" },
    { id: "middle", header: "Middle Name", value: (row) => row.details?.middle_name ?? "", filter: false, hidden: true },
    { id: "npi", header: "NPI" },
    { id: "legacy", header: "Legacy Id", value: (row) => row.legacy_id ?? "", filter: false, hidden: true },
    { id: "phone", header: "Phone #" },
    { id: "line1", header: "Address 1" },
    { id: "line2", header: "Address 2", hidden: true },
    { id: "city", header: "City" },
    { id: "state", header: "State" },
    { id: "zip", header: "Zip Code" },
    { id: "practice_name", header: "Office / Facility Name" },
    { id: "marketing", header: "Primary Marketing", value: (row) => members.name(row.rep_user_id), filter: false },
    { id: "portal", header: "Portal Access", value: (row) => portal(row.id), filter: false, hidden: true },
  ];

  return (
    <div className="ca-admin-page">
      <DataGrid
        label="Doctor / Provider"
        columns={columns}
        rows={people.data?.rows ?? []}
        total={people.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={people.isPending}
        error={people.error ? messageOf(people.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => open(row.id)}
        storageKey="admin-doctors"
        exportName="doctors"
        toolbar={
          <GridButtons>
            {canChange ? (
              <button type="button" className="cc-btn" onClick={() => open("new")}>
                Add Doctor
              </button>
            ) : null}
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setNpi(true)}>
              NPI Registry Search
            </button>
            <Checkbox label="Show Inactive" checked={inactive} onChange={(event) => setInactive(event.target.checked)} />
          </GridButtons>
        }
      />
      {npi ? <NpiRegistrySearch onClose={() => setNpi(false)} onOpen={open} /> : null}
    </div>
  );
}

const NO_SEARCH = { npi: "", first_name: "", last_name: "", taxonomy: "", postal_code: "", city: "", state: "" };

/** The old "NPI Registry Search" dialog: searches the national NPI registry (NPPES) for
 *  practitioners and adds a doctor from a result, or opens the doctor already added. While
 *  the registry is switched off the dialog says so, as the API answers. */
export function NpiRegistrySearch({ onClose, onOpen }: { onClose: () => void; onOpen: (personId: string) => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const [form, setForm] = useState(NO_SEARCH);
  const [results, setResults] = useState<NpiResult[] | null>(null);
  const [ready, setReady] = useState(true);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const canAdd = access.canWrite("directory.change");
  const set = (field: keyof typeof NO_SEARCH) => (value: string) => setForm((before) => ({ ...before, [field]: value }));

  const search = async () => {
    setProblem("");
    if (!Object.entries(form).some(([key, value]) => key !== "state" && value.trim())) {
      setProblem("Enter an NPI, a name, a taxonomy, a city or a postal code (a state alone is not enough).");
      return;
    }
    setBusy(true);
    try {
      const found = await searchRegistry(tenantId, { ...form, kind: "person" } as NpiSearch);
      setReady(found.ready);
      setResults(found.results);
    } catch (caught) {
      setProblem(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const columns: GridColumn<NpiResult>[] = [
    { id: "npi", header: "NPI Number" },
    { id: "first_name", header: "First Name" },
    { id: "last_name", header: "Last Name" },
    { id: "taxonomy", header: "Taxonomy Desc." },
    { id: "address", header: "Address", value: (row) => [row.line1, row.city, row.state, row.zip].filter(Boolean).join(", ") },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        row.person_id ? (
          <button type="button" className="ca-admin-link" onClick={() => onOpen(row.person_id!)}>
            Open
          </button>
        ) : canAdd ? (
          <button
            type="button"
            className="ca-admin-link"
            disabled={action.busy}
            onClick={() =>
              void action.run(() => addFromRegistry(tenantId, row.npi), "Doctor added successfully.", {
                refresh: [["classic", "admin", "doctors", tenantId]],
                after: (added) => {
                  if (added?.person) onOpen(added.person.id);
                },
              })
            }
          >
            Add
          </button>
        ) : null,
    },
  ];

  return (
    <Dialog
      title="NPI Registry Search"
      onClose={onClose}
      width={900}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void search()}>
            Search
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      {!ready ? (
        <div className="cc-alert" data-tone="info">
          The NPI registry is not set up for this organization yet.
        </div>
      ) : null}
      {problem ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {problem}
        </div>
      ) : null}
      <FormGrid>
        <TextField label="NPI Number" value={form.npi} onChange={(event) => set("npi")(event.target.value)} />
        <TextField label="First Name" value={form.first_name} onChange={(event) => set("first_name")(event.target.value)} />
        <TextField label="Last Name" value={form.last_name} onChange={(event) => set("last_name")(event.target.value)} />
        <TextField label="Taxonomy Desc." value={form.taxonomy} onChange={(event) => set("taxonomy")(event.target.value)} />
        <TextField label="Postal Code" value={form.postal_code} onChange={(event) => set("postal_code")(event.target.value)} />
        <TextField label="City" value={form.city} onChange={(event) => set("city")(event.target.value)} />
        <SelectField label="State" placeholder="Select" options={US_STATES.map(([value, label]) => ({ value, label }))} value={form.state} onChange={(event) => set("state")(event.target.value)} />
      </FormGrid>
      <DataGrid label="NPI Registry" columns={columns} rows={results ?? []} rowKey={(row) => row.npi} defaultPageSize={10} />
    </Dialog>
  );
}
