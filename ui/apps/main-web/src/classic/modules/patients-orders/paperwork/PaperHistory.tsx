import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchPaperHistory, type PaperMove } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";
import { usePeople } from "../shared/lookups";

/** Words for the `paperwork_kind` list's starting codes (the client's list wins when read). */
export const PAPER_KIND: Record<string, string> = {
  RX: "Prescription",
  CMN: "Certificate of medical necessity",
  DWO: "Written order",
  F2F: "Face-to-face note",
  DT: "Delivery ticket",
  OTH: "Other",
};

export const PAPER_STATE: Record<string, string> = {
  needed: "Needed",
  requested: "Requested",
  received: "Received",
  valid: "Signed and valid",
  expired: "Expired",
};

export const PURPOSE: Record<string, string> = { initial: "Initial", recertification: "Recertification", revision: "Revision" };

/** The old "CMN Audit" dialog: every move of one Rx/CMN, who made it and when. */
export function PaperHistoryDialog({ orderId, paperId, title, onClose }: { orderId: string; paperId: string; title: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const history = useQuery({
    queryKey: ["classic", "po", "paper-history", tenant.id, paperId],
    retry: false,
    queryFn: () => fetchPaperHistory(tenant.id, orderId, paperId),
  });
  const columns: GridColumn<PaperMove>[] = [
    { id: "event", header: "Event Type", value: (row) => words(row.action) },
    { id: "from", header: "Old Value", value: (row) => PAPER_STATE[row.from_state ?? ""] ?? row.from_state ?? "" },
    { id: "to", header: "New Value", value: (row) => PAPER_STATE[row.to_state] ?? row.to_state },
    { id: "note", header: "Note" },
    { id: "by", header: "Created By", value: (row) => people.nameOf(row.by_user) || words(row.by_module) },
    { id: "at", header: "Created On", value: (row) => mdyTime(row.at) },
  ];
  return (
    <Dialog title={title} width={860} onClose={onClose}>
      <DataGrid
        label={title}
        columns={columns}
        rows={history.data ?? []}
        rowKey={(row) => `${row.at}-${row.action}-${row.to_state}`}
        loading={history.isPending}
        error={history.error ? messageOf(history.error) : undefined}
        defaultPageSize={10}
      />
    </Dialog>
  );
}
