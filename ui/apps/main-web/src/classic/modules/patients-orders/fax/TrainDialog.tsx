import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { approveSuggestion, dismissSuggestion, fetchSuggestions, removeHint, type Fax, type ReaderHint, type Suggestion } from "../../../../features/intake/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, LoadState, useClassicToast, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";

/**
 * The old "Train Module": teaching the reader where fields sit. The reader learns from the
 * fields people correct; when the same correction comes back often enough it is suggested
 * here as a hint, and approving it teaches the reader. The hints already taught for this
 * document's sender come first.
 */

export function TrainDialog({ fax, canChange, onClose }: { fax: Fax; canChange: boolean; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const key = ["classic", "po", "reader-learning", tenant.id];
  const learning = useQuery({ queryKey: key, retry: false, queryFn: () => fetchSuggestions(tenant.id) });
  const act = useMutation({
    mutationFn: ({ run }: { run: () => Promise<unknown>; done: string }) => run(),
    onSuccess: (_found, { done }) => {
      toast.success(done);
      void client.invalidateQueries({ queryKey: key });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const sender = fax.sender.toLowerCase();
  const ofSender = (hint: ReaderHint) => Boolean(hint.sender) && sender.includes(hint.sender.toLowerCase());
  const hints = [...(learning.data?.hints ?? [])].sort((a, b) => Number(ofSender(b)) - Number(ofSender(a)));
  const suggestions = (learning.data?.suggestions ?? []).filter((item) => item.kind === "label");
  const suggestionColumns: GridColumn<Suggestion>[] = [
    { id: "field", header: "Field", value: (row) => words(row.field) },
    { id: "text", header: "What the reader would learn" },
    { id: "count", header: "Corrections", align: "right" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <span className="po-row-actions">
            <button type="button" className="cc-btn po-small" onClick={() => act.mutate({ run: () => approveSuggestion(tenant.id, row.key), done: "The reader learned it." })}>
              Teach
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked po-small"
              onClick={() => act.mutate({ run: () => dismissSuggestion(tenant.id, row.key, "Not right"), done: "Suggestion dismissed." })}
            >
              Dismiss
            </button>
          </span>
        ) : null,
    },
  ];
  const hintColumns: GridColumn<ReaderHint>[] = [
    { id: "field", header: "Field", value: (row) => words(row.field) },
    { id: "label", header: "Label on the page" },
    { id: "sender", header: "Sender", value: (row) => (ofSender(row) ? `${row.sender} (this document)` : row.sender || "Every sender") },
    { id: "approved_at", header: "Taught On", value: (row) => mdyTime(row.approved_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => act.mutate({ run: () => removeHint(tenant.id, row.id), done: "Hint removed." })}>
            Remove
          </button>
        ) : null,
    },
  ];
  return (
    <Dialog title="Train Module" width={900} onClose={onClose}>
      <LoadState loading={learning.isPending} error={learning.error} onRetry={() => void learning.refetch()}>
        <p className="cc-field-hint">
          The reader suggests a hint after the same field is corrected {learning.data?.learn_after ?? ""} times.
        </p>
        <h4 className="po-section-title">Suggested</h4>
        <DataGrid label="Suggested hints" columns={suggestionColumns} rows={suggestions} rowKey={(row) => row.key} emptyText="Nothing to teach yet." defaultPageSize={5} />
        <h4 className="po-section-title">Taught</h4>
        <DataGrid label="Taught hints" columns={hintColumns} rows={hints} rowKey={(row) => row.id} emptyText="No hints taught yet." defaultPageSize={5} />
      </LoadState>
    </Dialog>
  );
}
