import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  downloadDocument,
  fetchDocument,
  fetchDocumentLinks,
  fetchVersions,
  saveFile,
  setDocumentActive,
  sizeText,
  unlinkDocument,
  type DocumentLink,
  type DocumentVersion,
} from "../../../../features/documents/api";
import { messageOf } from "../../../../lib/api";
import { Card, DataGrid, LoadState, Tabs, useClassicAccess, useClassicHeader, useClassicToast, useConfirm, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";
import { useLists, usePeople } from "../shared/lookups";
import "../shared/po.css";
import "./documents.css";
import { ChangeDocumentDialog, CopyMoveDialog, DocumentPreview, OWNER_LABEL } from "./DocumentDialogs";
import { DOCS_PATH } from "./DocumentManagementPage";

/** One document from Document Management ("File Details"): the viewer, its details, its
 *  versions and the records it shows on, with the list's tools. */

const USER = "/classic/dashboard/user";

export function recordLink(type: string, id: string): string | null {
  if (type === "contact") return `${USER}/patientManagement/${id}`;
  if (type === "order") return `${USER}/orders/${id}`;
  return null;
}

function RecordName({ type, id }: { type: string; id: string }) {
  const to = recordLink(type, id);
  const text = OWNER_LABEL[type] ?? words(type);
  return to ? <Link to={to}>{text}</Link> : <span>{text}</span>;
}

export function DocumentPage() {
  const { documentId = "" } = useParams();
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const client = useQueryClient();
  const access = useClassicAccess();
  const lists = useLists();
  const people = usePeople();
  const [dialog, setDialog] = useState<"type" | "rename" | "copy" | null>(null);
  const canChange = access.canWrite("documents.change");

  const document = useQuery({ queryKey: ["classic", "po", "document", tenant.id, documentId], retry: false, queryFn: () => fetchDocument(tenant.id, documentId) });
  const versions = useQuery({ queryKey: ["classic", "po", "document-versions", tenant.id, documentId], retry: false, queryFn: () => fetchVersions(tenant.id, documentId) });
  const links = useQuery({ queryKey: ["classic", "po", "document-links", tenant.id, documentId], retry: false, queryFn: () => fetchDocumentLinks(tenant.id, documentId) });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po"] });

  const run = useMutation({
    mutationFn: (what: { done: string; call: () => Promise<unknown> }) => what.call(),
    onSuccess: (_found, what) => {
      toast.success(what.done);
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  const found = document.data;
  const header = useMemo(
    () => ({
      title: found ? found.title || lists.labelOf("document_type", found.kind) : "Document",
      actions: (
        <>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() =>
              void downloadDocument(tenant.id, documentId)
                .then(saveFile)
                .catch((caught: unknown) => toast.error(messageOf(caught)))
            }
          >
            Download
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(DOCS_PATH)}>
            Back
          </button>
        </>
      ),
    }),
    [found, lists, tenant.id, documentId, navigate, toast],
  );
  useClassicHeader(header);

  const versionColumns: GridColumn<DocumentVersion>[] = [
    { id: "number", header: "Version", width: 80, align: "right" },
    { id: "action", header: "Action", value: (row) => words(row.action) },
    { id: "detail", header: "Detail" },
    { id: "page_count", header: "Pages", width: 70, align: "right" },
    { id: "size", header: "Size", value: (row) => sizeText(row.size_bytes) },
    { id: "made_by", header: "Created By", value: (row) => people.nameOf(row.made_by) },
    { id: "made_at", header: "Created On", value: (row) => mdyTime(row.made_at) },
  ];
  const linkColumns: GridColumn<DocumentLink>[] = [
    { id: "owner_type", header: "Type", value: (row) => OWNER_LABEL[row.owner_type] ?? words(row.owner_type), cell: (row) => <RecordName type={row.owner_type} id={row.owner_id} /> },
    { id: "created_by", header: "Created By", value: (row) => people.nameOf(row.created_by) },
    { id: "created_at", header: "Created On", value: (row) => mdyTime(row.created_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="po-link"
            onClick={() =>
              void (async () => {
                if (await confirm({ message: "Remove this document from the record?", danger: true })) {
                  run.mutate({ done: "Link removed.", call: () => unlinkDocument(tenant.id, documentId, row.id) });
                }
              })()
            }
          >
            Remove
          </button>
        ) : null,
    },
  ];

  return (
    <LoadState loading={document.isPending} error={document.error} onRetry={() => void document.refetch()}>
      {found ? (
        <div className="po-split po-doc-split">
          <div>
            <Card title="File Details">
              <dl className="po-facts" style={{ flexDirection: "column" }}>
                <div>
                  <dt>File Name</dt>
                  <dd>{found.title}</dd>
                </div>
                <div>
                  <dt>Document Type</dt>
                  <dd>{lists.labelOf("document_type", found.kind)}</dd>
                </div>
                <div>
                  <dt>Belongs To</dt>
                  <dd>
                    <RecordName type={found.owner_type} id={found.owner_id} />
                  </dd>
                </div>
                <div>
                  <dt>Pages</dt>
                  <dd>{found.page_count}</dd>
                </div>
                <div>
                  <dt>Size</dt>
                  <dd>{sizeText(found.size_bytes)}</dd>
                </div>
                <div>
                  <dt>Received On</dt>
                  <dd>{mdyTime(found.received_at)}</dd>
                </div>
                <div>
                  <dt>Created By</dt>
                  <dd>{people.nameOf(found.created_by) || words(found.source)}</dd>
                </div>
                <div>
                  <dt>Status</dt>
                  <dd>{found.active ? "Active" : "Deleted"}</dd>
                </div>
              </dl>
              {canChange ? (
                <div className="po-actions">
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setDialog("copy")}>
                    Copy/Move
                  </button>
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setDialog("type")}>
                    Change Document Type
                  </button>
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setDialog("rename")}>
                    Rename
                  </button>
                  <button
                    type="button"
                    className={found.active ? "cc-btn cc-btn-warn po-small" : "cc-btn po-small"}
                    onClick={() =>
                      void (async () => {
                        if (!found.active || (await confirm({ message: "Delete this document?", danger: true }))) {
                          run.mutate({ done: found.active ? "Document deleted successfully." : "Document restored.", call: () => setDocumentActive(tenant.id, documentId, !found.active) });
                        }
                      })()
                    }
                  >
                    {found.active ? "Delete" : "Restore"}
                  </button>
                </div>
              ) : null}
            </Card>
            <Tabs
              label="Document"
              items={[
                {
                  id: "versions",
                  label: "Versions",
                  content: (
                    <LoadState loading={versions.isPending} error={versions.error}>
                      <DataGrid label="Versions" columns={versionColumns} rows={versions.data ?? []} rowKey={(row) => String(row.number)} defaultPageSize={10} />
                    </LoadState>
                  ),
                },
                {
                  id: "links",
                  label: "Also Shown On",
                  content: (
                    <LoadState loading={links.isPending} error={links.error}>
                      <DataGrid label="Links" columns={linkColumns} rows={links.data ?? []} rowKey={(row) => row.id} defaultPageSize={10} emptyText="Shown only on the record it belongs to." />
                    </LoadState>
                  ),
                },
              ]}
            />
          </div>
          <DocumentPreview key={`${found.id}-${found.version}`} document={found} />
          {dialog === "copy" ? <CopyMoveDialog documents={[found]} onClose={() => setDialog(null)} onDone={refresh} /> : null}
          {dialog === "type" || dialog === "rename" ? <ChangeDocumentDialog document={found} mode={dialog} onClose={() => setDialog(null)} onDone={refresh} /> : null}
        </div>
      ) : null}
    </LoadState>
  );
}
