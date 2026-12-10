import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import { fetchMerges, type Contact } from "../../../../../features/contacts/api";
import { fetchHistory, type ChangeEntry } from "../../../../../features/contacts/recordApi";
import { DataGrid, DateField, FormGrid, LoadState, SelectField, type GridColumn } from "../../../../components";
import { mdyTime } from "../../shared/format";
import { usePeople } from "../../shared/lookups";

/**
 * The old Audit tab: who changed the patient and when, field by field, filtered by date and
 * user (Search / Clear). "Show Archive" No shows the last 12 months, Yes everything. The
 * rows are the contact's change journal (the medical part only for those who may see it),
 * its call consent and its merges.
 */

export interface AuditRow {
  id: string;
  at: string;
  by: string;
  action: string;
  detail: string;
}

/** One change entry as the old grid's Description: each field with its value before and after. */
export function changeText(entry: ChangeEntry): string {
  if (!entry.changes.length) return entry.what;
  const fields = entry.changes.map((change) => `${change.label}: ${change.before || "(blank)"} → ${change.after || "(blank)"}`).join("; ");
  return entry.what ? `${entry.what} (${fields})` : fields;
}

const ACTION: Record<string, string> = { contact: "Changed", profile: "Medical", link: "Contacts", alert: "Alert", clinical: "Clinical" };

export function auditRows(
  contact: Contact,
  merges: { id: string; kept_id: string; merged_id: string; merged_by: string; merged_at: string }[],
  nameOf: (id: string | null) => string,
  history: ChangeEntry[] | null = null,
): AuditRow[] {
  const rows: AuditRow[] = [{ id: "created", at: contact.created_at, by: nameOf(contact.created_by) || contact.source, action: "Added", detail: "Patient added" }];
  if (history?.length) {
    for (const entry of history) rows.push({ id: `h-${entry.id}`, at: entry.at, by: nameOf(entry.by), action: ACTION[entry.part] ?? "Changed", detail: changeText(entry) });
  } else if (contact.updated_at && contact.updated_at !== contact.created_at) {
    rows.push({ id: "updated", at: contact.updated_at, by: nameOf(contact.updated_by), action: "Changed", detail: "Patient information changed" });
  }
  if (contact.consent?.call_recorded_at) {
    rows.push({
      id: "consent",
      at: contact.consent.call_recorded_at,
      by: "",
      action: "Consent",
      detail: `Consent to calls: ${contact.consent.call ? "given" : "withdrawn"}${contact.consent.call_written ? " (written permission on file)" : ""}`,
    });
  }
  for (const merge of merges) {
    rows.push({
      id: merge.id,
      at: merge.merged_at,
      by: nameOf(merge.merged_by),
      action: "Merged",
      detail: merge.kept_id === contact.id ? "Another patient record was merged into this one" : "This record was merged into another patient",
    });
  }
  return rows.sort((a, b) => b.at.localeCompare(a.at));
}

/** The first day "Show Archive: No" still shows: twelve months before `today`. */
export function archiveCutoff(today: Date = new Date()): string {
  const cut = new Date(today);
  cut.setFullYear(cut.getFullYear() - 1);
  return cut.toISOString().slice(0, 10);
}

interface Applied {
  from: string;
  to: string;
  user: string;
  archive: boolean;
}

export function AuditTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [user, setUser] = useState("");
  const [archive, setArchive] = useState("no");
  const [applied, setApplied] = useState<Applied>({ from: "", to: "", user: "", archive: false });
  const merges = useQuery({ queryKey: ["classic", "po", "merges", tenant.id, contact.id], retry: false, queryFn: () => fetchMerges(tenant.id, contact.id) });
  const history = useQuery({ queryKey: ["classic", "po", "history", tenant.id, contact.id], retry: false, queryFn: () => fetchHistory(tenant.id, contact.id) });
  const cutoff = archiveCutoff();
  const rows = auditRows(contact, merges.data ?? [], people.nameOf, history.data?.changes ?? null).filter(
    (row) =>
      (applied.archive || row.at.slice(0, 10) >= cutoff) &&
      (!applied.from || row.at.slice(0, 10) >= applied.from) &&
      (!applied.to || row.at.slice(0, 10) <= applied.to) &&
      (!applied.user || row.by === people.nameOf(applied.user)),
  );
  const columns: GridColumn<AuditRow>[] = [
    { id: "at", header: "Date", cell: (row) => mdyTime(row.at) },
    { id: "by", header: "User" },
    { id: "action", header: "Action" },
    { id: "detail", header: "Description" },
  ];
  return (
    <div>
      <div className="po-filters">
        <FormGrid>
          <DateField label="From Date" value={from} onChange={(event) => setFrom(event.target.value)} />
          <DateField label="To Date" value={to} onChange={(event) => setTo(event.target.value)} />
          <SelectField label="User" placeholder="Select" options={people.options} value={user} onChange={(event) => setUser(event.target.value)} />
          <SelectField
            label="Show Archive"
            options={[
              { value: "no", label: "No" },
              { value: "yes", label: "Yes" },
            ]}
            value={archive}
            onChange={(event) => setArchive(event.target.value)}
          />
        </FormGrid>
        <div className="po-actions">
          <button type="button" className="cc-btn" onClick={() => setApplied({ from, to, user, archive: archive === "yes" })}>
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setFrom("");
              setTo("");
              setUser("");
              setArchive("no");
              setApplied({ from: "", to: "", user: "", archive: false });
            }}
          >
            Clear
          </button>
        </div>
      </div>
      {history.data?.medical_hidden ? <p className="pt-muted">Changes to the medical details are left out: they need the patient profile permission.</p> : null}
      <LoadState loading={(merges.isPending && !merges.isError) || (history.isPending && !history.isError)} error={undefined}>
        <DataGrid label="Audit" columns={columns} rows={rows} rowKey={(row) => row.id} />
      </LoadState>
    </div>
  );
}
