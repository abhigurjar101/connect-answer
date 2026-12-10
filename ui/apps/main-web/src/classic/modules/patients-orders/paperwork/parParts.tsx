import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { AUTH_STATUS, fetchAuthorization } from "../../../../features/coverage/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";
import { usePeople } from "../shared/lookups";

/** The PAR's own log, as the coverage module keeps it: every call, submission and answer. */
type LogEntry = Awaited<ReturnType<typeof fetchAuthorization>>["log"][number];

export function useAuthorization(id: string) {
  const { tenant } = useWorkspace();
  return useQuery({ queryKey: ["classic", "po", "par", tenant.id, id], retry: false, queryFn: () => fetchAuthorization(tenant.id, id) });
}

/** The old "PAR Audit" grid: the status changes of one PAR. */
export function ParAuditGrid({ authorizationId }: { authorizationId: string }) {
  const par = useAuthorization(authorizationId);
  const people = usePeople();
  const number = par.data?.authorization.number ?? "";
  const moves = (par.data?.log ?? []).filter((entry) => entry.status);
  const columns: GridColumn<LogEntry>[] = [
    { id: "parNo", header: "PAR No", value: () => number },
    { id: "eventPage", header: "Event Page", value: () => "PAR" },
    { id: "eventType", header: "Event Type", value: (row) => words(row.action) },
    { id: "fieldName", header: "Field Name", value: () => "PAR Status" },
    { id: "newValue", header: "New Value", value: (row) => AUTH_STATUS[row.status ?? ""] ?? row.status ?? "" },
    { id: "note", header: "Note" },
    { id: "createdBy", header: "Created By", value: (row) => people.nameOf(row.by) || "System" },
    { id: "createdOn", header: "Created On", value: (row) => mdyTime(row.at) },
  ];
  return (
    <DataGrid
      label="PAR Audit"
      columns={columns}
      rows={moves}
      rowKey={(row) => `${row.at}-${row.action}`}
      loading={par.isPending}
      error={par.error ? messageOf(par.error) : undefined}
      defaultPageSize={10}
    />
  );
}

/** The old PAR communication log: calls, portal and fax submissions, and their results. */
export function ParLogGrid({ authorizationId }: { authorizationId: string }) {
  const par = useAuthorization(authorizationId);
  const people = usePeople();
  const columns: GridColumn<LogEntry>[] = [
    { id: "at", header: "Date", value: (row) => mdyTime(row.at) },
    { id: "channel", header: "Channel", value: (row) => words(row.channel) },
    { id: "action", header: "Action", value: (row) => words(row.action) },
    { id: "result", header: "Result", value: (row) => words(row.result) },
    { id: "reference", header: "Reference #" },
    { id: "contact", header: "Spoke To" },
    { id: "by", header: "Created By", value: (row) => people.nameOf(row.by) || "System" },
    { id: "note", header: "Comments" },
  ];
  return (
    <DataGrid
      label="Communication"
      columns={columns}
      rows={par.data?.log ?? []}
      rowKey={(row) => `${row.at}-${row.action}-${row.channel}`}
      loading={par.isPending}
      error={par.error ? messageOf(par.error) : undefined}
      defaultPageSize={10}
    />
  );
}

export function ParAuditDialog({ authorizationId, onClose }: { authorizationId: string; onClose: () => void }) {
  return (
    <Dialog title="PAR Audit" width={900} onClose={onClose}>
      <ParAuditGrid authorizationId={authorizationId} />
    </Dialog>
  );
}

export function ParLogDialog({ authorizationId, onClose }: { authorizationId: string; onClose: () => void }) {
  return (
    <Dialog title="Communication" width={900} onClose={onClose}>
      <ParLogGrid authorizationId={authorizationId} />
    </Dialog>
  );
}
