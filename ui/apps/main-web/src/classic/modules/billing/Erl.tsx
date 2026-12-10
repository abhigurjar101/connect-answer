import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchRemittances, postRemittance, REMITTANCE_STATUS, type Remittance } from "../../../features/billing/api";
import { downloadEdiFile, saveText } from "../../../features/billing/ediApi";
import { messageOf } from "../../../lib/api";
import { DataGrid, Dialog, StatusChip, Tabs, useClassicAccess, useClassicToast, type GridColumn } from "../../components";
import { RemittanceView } from "./RemittanceView";
import { choiceColumn, money, useChosen, usePayers, usePeople, usDate, useTenantId } from "./shared";

/**
 * The old ERL pages: the electronic remittances from the clearinghouse, Open ERL (not yet
 * posted) and Closed ERL (posted), "Post ERL" for the chosen ones, and "View ERL Details".
 */

function ErlList({ open }: { open: boolean }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const payers = usePayers();
  const people = usePeople();
  const chosen = useChosen();
  const [viewing, setViewing] = useState<Remittance | null>(null);
  const [busy, setBusy] = useState(false);
  const erl = useQuery({
    queryKey: ["classic", "billing", "erl", tenantId],
    retry: false,
    queryFn: () => fetchRemittances(tenantId, { limit: 200 }).then((found) => found.rows.filter((row) => row.source === "clearinghouse")),
  });
  const rows = (erl.data ?? []).filter((row) => (row.status === "posted") !== open);
  const canPost = open && access.canWrite("billing.payments.post");

  /** Downloads the 835 file the remittance was read from. */
  const download = async (fileId: string) => {
    try {
      const found = await downloadEdiFile(tenantId, fileId);
      saveText(found.file.name, found.content);
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  const post = async () => {
    setBusy(true);
    let posted = 0;
    const problems: string[] = [];
    for (const id of chosen.ids) {
      try {
        await postRemittance(tenantId, id);
        posted += 1;
      } catch (caught) {
        problems.push(`${rows.find((row) => row.id === id)?.reference ?? ""}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    chosen.clear();
    void erl.refetch();
    if (posted) toast.success(`${posted} ERL posted.`);
    if (problems.length) toast.error(problems.join(" "));
  };

  const columns: GridColumn<Remittance>[] = [
    ...(canPost ? [choiceColumn<Remittance>(chosen, (row) => row.id, (row) => `ERL ${row.reference}`)] : []),
    { id: "reference", header: "Payment ID" },
    { id: "paid_on", header: "Payment Date", value: (row) => usDate(row.paid_on) },
    { id: "method", header: "Payment Method", value: () => "EFT" },
    { id: "trace_number", header: "Check No" },
    { id: "payer", header: "Payer Name", value: (row) => payers.name(row.payer_id) },
    { id: "total", header: "Total Payment($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "claims", header: "Total No. of Claims", align: "right", value: (row) => row.claim_count ?? 0 },
    { id: "posted_by", header: "Posted By", value: (row) => (row.posted_at ? people.name(row.by_user) : "") },
    { id: "posted_at", header: "Posted Date", value: (row) => usDate(row.posted_at) },
    { id: "status", header: "Inprocess", value: (row) => REMITTANCE_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={REMITTANCE_STATUS[row.status] ?? row.status} /> },
    {
      id: "file",
      header: "ERL File",
      hidden: true,
      sortable: false,
      filter: false,
      value: (row) => (row.edi_file_id ? "Yes" : ""),
      cell: (row) => {
        const fileId = row.edi_file_id;
        return fileId ? (
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={(event) => {
              event.stopPropagation();
              void download(fileId);
            }}
          >
            Download
          </button>
        ) : null;
      },
    },
    { id: "received_at", header: "ERL File Date", value: (row) => usDate(row.received_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button
          type="button"
          className="cc-btn cc-btn-stroked"
          onClick={(event) => {
            event.stopPropagation();
            setViewing(row);
          }}
        >
          View
        </button>
      ),
    },
  ];

  return (
    <div>
      <DataGrid
        label={open ? "Open ERL" : "Closed ERL"}
        columns={columns}
        rows={rows}
        loading={erl.isPending}
        error={erl.error ? messageOf(erl.error) : undefined}
        rowKey={(row) => row.id}
        storageKey={`billing-erl-${open ? "open" : "closed"}`}
        exportName="erl"
      />
      {canPost ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void post()}>
            Post ERL
          </button>
        </div>
      ) : null}
      {viewing ? (
        <Dialog
          title="View ERL Details"
          width={1100}
          onClose={() => {
            setViewing(null);
            void erl.refetch();
          }}
          actions={
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setViewing(null);
                void erl.refetch();
              }}
            >
              Cancel
            </button>
          }
        >
          <RemittanceView remittanceId={viewing.id} title="Payment Information" />
        </Dialog>
      ) : null}
    </div>
  );
}

export function ErlPage() {
  return (
    <Tabs
      label="ERL"
      items={[
        { id: "open", label: "Open ERL", content: <ErlList open /> },
        { id: "closed", label: "Closed ERL", content: <ErlList open={false} /> },
      ]}
    />
  );
}
