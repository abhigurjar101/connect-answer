import { useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { guarded } from "../../../../lib/access";
import { apiCall } from "../../../../lib/api";
import { DataGrid, Dialog, LoadState, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";
import { usePeople } from "../shared/lookups";

/**
 * The old grids' "Audit" column: who added or changed the record and which fields, from
 * the organization's change trail (never the values). Reading it needs the audit trail's
 * permission; without it the dialog says so.
 */

export interface RecordChange {
  id: string;
  occurred_at: string;
  actor_kind: string;
  actor_id: string | null;
  action: string;
  fields: string[];
}

const ACTION: Record<string, string> = { added: "Added", changed: "Changed", removed: "Removed" };

export const fetchRecordChanges = (tenantId: string, recordType: string, recordId: string) =>
  guarded("organization.audit", "the change trail", () =>
    apiCall<{ changes: RecordChange[]; total: number }>(
      `/tenants/${tenantId}/audit/changes?record_type=${encodeURIComponent(recordType)}&record_id=${encodeURIComponent(recordId)}&limit=200`,
    ),
  ).then((found) => found.changes);

function AuditTrail({ recordType, recordId }: { recordType: string; recordId: string }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const changes = useQuery({
    queryKey: ["classic", "po", "audit", tenant.id, recordType, recordId],
    retry: false,
    queryFn: () => fetchRecordChanges(tenant.id, recordType, recordId),
  });
  const columns: GridColumn<RecordChange>[] = [
    { id: "occurred_at", header: "Date", value: (row) => mdyTime(row.occurred_at) },
    {
      id: "actor",
      header: "Changed By",
      value: (row) => (row.actor_kind === "system" ? "System" : row.actor_kind === "staff" ? "Support staff" : people.nameOf(row.actor_id) || "Someone"),
    },
    { id: "action", header: "Action", value: (row) => ACTION[row.action] ?? words(row.action) },
    { id: "fields", header: "Fields", value: (row) => row.fields.map(words).join(", ") },
  ];
  return (
    <LoadState loading={changes.isPending} error={changes.error}>
      <DataGrid label="Audit" columns={columns} rows={changes.data ?? []} rowKey={(row) => row.id} emptyText="No Rows To Show" defaultPageSize={10} />
    </LoadState>
  );
}

/** The Audit column's button: opens the record's change trail. */
export function AuditButton({ recordType, recordId, label }: { recordType: string; recordId: string; label: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="cc-icon-button"
        title="Audit"
        aria-label={`Audit of ${label}`}
        onClick={(event) => {
          event.stopPropagation();
          setOpen(true);
        }}
      >
        <History size={16} aria-hidden />
      </button>
      {open ? (
        <Dialog title={`Audit - ${label}`} width={760} onClose={() => setOpen(false)}>
          <AuditTrail recordType={recordType} recordId={recordId} />
        </Dialog>
      ) : null}
    </>
  );
}
