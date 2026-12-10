import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { downloadDocument, saveFile } from "../../../../features/documents/api";
import { fetchLibrary } from "../../../../features/messaging/libraryApi";
import { fetchOrders, fetchPapers, printForm, type Order } from "../../../../features/orders/api";
import { fetchLinkedPapers, fetchPaperLinks, linkPaper, unlinkPaper } from "../../../../features/orders/orderTypesApi";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, FormGrid, LoadState, SelectField, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime, words } from "../shared/format";
import { useOrderLists, useRefreshOrder } from "./data";

/**
 * The order page's Rx/CMN links and the small actions of its header: "Rx/CMN Link" (use a
 * paper of the patient's other orders on this one), "Conjoin" (use one of this order's papers
 * on the patient's other orders), "Print Barcode" (the order's barcode label, filed with its
 * documents) and "Calling Script" (the organization's phone scripts).
 */

const closed = (order: Order) => order.status === "done" || order.status === "cancelled";

/** Prints the barcode label form and hands the person the file. */
export function useBarcodePrint(order: Order) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  return useMutation({
    mutationFn: () => printForm(tenant.id, order.id, "barcode_label"),
    onSuccess: async (form) => {
      toast.success("Barcode label printed and filed with the order's documents.");
      refresh();
      try {
        saveFile(await downloadDocument(tenant.id, form.current_document_id));
      } catch {
        // Filed; it can be downloaded from Documents.
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
}

/** "Rx/CMN Link": papers of the patient's other orders used on this order. */
export function RxCmnLinkDialog({ order, canChange, onClose }: { order: Order; canChange: boolean; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const [chosen, setChosen] = useState("");
  const linked = useQuery({ queryKey: ["classic", "po", "linked-papers", tenant.id, order.id], retry: false, queryFn: () => fetchLinkedPapers(tenant.id, order.id) });
  const candidates = useQuery({
    queryKey: ["classic", "po", "link-candidates", tenant.id, order.id],
    retry: false,
    queryFn: async () => {
      const others = (await fetchOrders(tenant.id, { contact_id: order.contact_id, limit: 100 })).rows.filter((other) => other.id !== order.id);
      const papers = await Promise.all(others.map(async (other) => (await fetchPapers(tenant.id, other.id)).map((paper) => ({ paper, other }))));
      return papers.flat().filter(({ paper }) => ["received", "valid"].includes(paper.state));
    },
  });
  const link = useMutation({
    mutationFn: () => {
      const [fromOrder, paperId] = chosen.split("|");
      return linkPaper(tenant.id, fromOrder ?? "", paperId ?? "", order.id);
    },
    onSuccess: () => {
      toast.success("Rx/CMN linked to this order.");
      setChosen("");
      void linked.refetch();
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const used = new Set((linked.data ?? []).map((row) => row.paper_id));
  const columns: GridColumn<NonNullable<typeof linked.data>[number]>[] = [
    { id: "kind", header: "Rx/CMN Type", value: (row) => lists.labelOf("paperwork_kind", row.kind) },
    { id: "from_order_number", header: "From Order #" },
    { id: "state", header: "Status", value: (row) => words(row.state) },
    { id: "valid_until", header: "Valid Until", value: (row) => mdy(row.valid_until) },
  ];
  return (
    <Dialog
      title="Rx/CMN Link"
      onClose={onClose}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          {canChange && !closed(order) ? (
            <button type="button" className="cc-btn" disabled={!chosen || link.isPending} onClick={() => link.mutate()}>
              Link
            </button>
          ) : null}
        </>
      }
    >
      <DataGrid label="Rx/CMN linked to this order" columns={columns} rows={linked.data ?? []} rowKey={(row) => row.link_id} loading={linked.isPending} error={linked.error ? messageOf(linked.error) : undefined} emptyText="No Rx/CMN of other orders is linked." />
      {canChange && !closed(order) ? (
        <LoadState loading={candidates.isPending} error={candidates.error}>
          <FormGrid>
            <SelectField
              label="Rx/CMN of the patient's other orders"
              placeholder="Select"
              options={(candidates.data ?? [])
                .filter(({ paper }) => !used.has(paper.id))
                .map(({ paper, other }) => ({ value: `${other.id}|${paper.id}`, label: `${lists.labelOf("paperwork_kind", paper.kind)} - Order ${other.number}${paper.valid_until ? ` (valid until ${mdy(paper.valid_until)})` : ""}` }))}
              value={chosen}
              onChange={(event) => setChosen(event.target.value)}
            />
          </FormGrid>
        </LoadState>
      ) : null}
    </Dialog>
  );
}

/** "Conjoin": one of this order's papers used on the patient's other open orders. */
export function ConjoinDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const [paperId, setPaperId] = useState("");
  const [target, setTarget] = useState("");
  const papers = useQuery({ queryKey: ["classic", "po", "order-papers", tenant.id, order.id], retry: false, queryFn: () => fetchPapers(tenant.id, order.id) });
  const others = useQuery({
    queryKey: ["classic", "po", "conjoin-orders", tenant.id, order.contact_id],
    retry: false,
    queryFn: async () => (await fetchOrders(tenant.id, { contact_id: order.contact_id, limit: 100 })).rows.filter((other) => other.id !== order.id && !closed(other)),
  });
  const links = useQuery({
    queryKey: ["classic", "po", "paper-links", tenant.id, paperId],
    enabled: Boolean(paperId),
    retry: false,
    queryFn: () => fetchPaperLinks(tenant.id, order.id, paperId),
  });
  const run = useMutation({
    mutationFn: (action: { kind: "link" } | { kind: "unlink"; linkId: string }) =>
      action.kind === "link" ? linkPaper(tenant.id, order.id, paperId, target) : unlinkPaper(tenant.id, order.id, paperId, action.linkId),
    onSuccess: (_found, action) => {
      toast.success(action.kind === "link" ? "Rx/CMN conjoined with the order." : "The other order no longer uses this Rx/CMN.");
      setTarget("");
      void links.refetch();
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const rows = (links.data ?? []).filter((row) => !row.unlinked_at);
  return (
    <Dialog
      title="Conjoin Rx/CMN with Order"
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          <button type="button" className="cc-btn" disabled={!paperId || !target || run.isPending} onClick={() => run.mutate({ kind: "link" })}>
            Conjoin
          </button>
        </>
      }
    >
      <LoadState loading={papers.isPending || others.isPending} error={papers.error ?? others.error}>
        <FormGrid>
          <SelectField
            label="Rx/CMN"
            required
            placeholder="Select"
            options={(papers.data ?? []).map((paper) => ({ value: paper.id, label: `${lists.labelOf("paperwork_kind", paper.kind)}${paper.valid_until ? ` (valid until ${mdy(paper.valid_until)})` : ""}` }))}
            value={paperId}
            onChange={(event) => setPaperId(event.target.value)}
          />
          <SelectField label="Order" required placeholder="Select" options={(others.data ?? []).map((other) => ({ value: other.id, label: other.number }))} value={target} onChange={(event) => setTarget(event.target.value)} />
        </FormGrid>
        {paperId ? (
          <DataGrid
            label="Orders using this Rx/CMN"
            columns={[
              { id: "order_number", header: "Order #" },
              { id: "linked_at", header: "Since", value: (row) => mdyTime(row.linked_at) },
              {
                id: "remove",
                header: "Remove",
                sortable: false,
                filter: false,
                cell: (row) => (
                  <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={run.isPending} onClick={() => run.mutate({ kind: "unlink", linkId: row.id })}>
                    Remove
                  </button>
                ),
              },
            ]}
            rows={rows}
            rowKey={(row) => row.id}
            loading={links.isPending}
            emptyText="Only this order uses the Rx/CMN."
          />
        ) : null}
      </LoadState>
    </Dialog>
  );
}

/** "Calling Script": the organization's phone scripts, from its template library. */
export function CallingScriptDialog({ onClose }: { onClose: () => void }) {
  const { tenant } = useWorkspace();
  const [chosen, setChosen] = useState("");
  const scripts = useQuery({ queryKey: ["classic", "po", "calling-scripts", tenant.id], retry: false, queryFn: () => fetchLibrary(tenant.id, "voice") });
  const active = (scripts.data?.templates ?? []).filter((one) => one.active);
  const shown = active.find((one) => one.id === chosen) ?? active.find((one) => one.is_default) ?? active[0];
  return (
    <Dialog
      title="Calling Script"
      onClose={onClose}
      width={720}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <LoadState loading={scripts.isPending} error={scripts.error}>
        {active.length === 0 ? (
          <p className="cc-loading">No calling scripts are set up. An owner adds them in the template library.</p>
        ) : (
          <>
            <SelectField label="Script" options={active.map((one) => ({ value: one.id, label: one.name }))} value={shown?.id ?? ""} onChange={(event) => setChosen(event.target.value)} />
            <p style={{ whiteSpace: "pre-wrap" }}>{shown?.body}</p>
          </>
        )}
      </LoadState>
    </Dialog>
  );
}
