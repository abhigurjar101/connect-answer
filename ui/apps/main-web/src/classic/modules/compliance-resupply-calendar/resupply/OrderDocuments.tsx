import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  downloadDocument,
  fetchDocuments,
  readBase64,
  saveDocument,
  saveFile,
  sizeText,
  uploadDocument,
  type StoredDocument,
} from "../../../../features/documents/api";
import { labelOf } from "../../../../features/records/lists";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  FileUpload,
  FormGrid,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { NOTE_RECORD } from "./notesApi";
import { useManagedOrder } from "./PatientManagement";
import { choices, dateTimeText, useLists, usePeople } from "./shared";

/**
 * The old Documents tab of a resupply order: the upload box (Type, the file, Upload and
 * Clear) above the documents grid. Documents belong to the cycle, as on the new UI's cycle
 * page, so their category is the order document category; a note given at upload is kept
 * on the document.
 */

/** The old category of a document filed on an order (`document_category` list). */
export const ORDER_DOCUMENT_CATEGORY = "OD";
export function OrderDocuments() {
  const { tenant } = useWorkspace();
  const { cycle } = useManagedOrder();
  const access = useClassicAccess();
  const canUpload = access.canWrite("documents.change");
  const toast = useClassicToast();
  const client = useQueryClient();
  const lists = useLists();
  const people = usePeople();
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  const documents = useQuery({
    queryKey: ["classic", "resupply", "documents", tenant.id, cycle.id],
    retry: false,
    queryFn: () => fetchDocuments(tenant.id, { owner_type: NOTE_RECORD, owner_id: cycle.id, limit: 200 }),
  });

  const clear = () => {
    setKind("");
    setTitle("");
    setNote("");
    setFiles([]);
    setProblem("");
    setRound((count) => count + 1);
  };

  const upload = async () => {
    if (!kind) return setProblem("Type is Required");
    if (!files.length) return setProblem("Choose a file to upload.");
    setProblem("");
    setBusy(true);
    try {
      for (const file of files) {
        const kept = await uploadDocument(tenant.id, {
          owner_type: NOTE_RECORD,
          owner_id: cycle.id,
          kind,
          title: title.trim() || file.name,
          content_type: file.type || "application/pdf",
          data: await readBase64(file),
        });
        if (note.trim()) await saveDocument(tenant.id, kept.id, kept.kind, kept.title, note.trim());
      }
      toast.success("Saved Successfully.");
      clear();
      await client.invalidateQueries({ queryKey: ["classic", "resupply", "documents", tenant.id, cycle.id] });
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const download = async (row: StoredDocument) => {
    try {
      saveFile(await downloadDocument(tenant.id, row.id));
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  const columns: GridColumn<StoredDocument>[] = [
    { id: "category", header: "Category", filter: false, sortable: false, value: () => labelOf(lists, "document_category", ORDER_DOCUMENT_CATEGORY) },
    { id: "title", header: "Name" },
    { id: "kind", header: "Document Type", value: (row) => labelOf(lists, "document_type", row.kind) },
    { id: "notes", header: "Notes", filter: false, sortable: false, value: (row) => row.note ?? "" },
    { id: "created_by", header: "Uploaded By", value: (row) => people.name(row.created_by, row.source) },
    { id: "received_at", header: "Uploaded Date", value: (row) => dateTimeText(row.received_at) },
    { id: "size_bytes", header: "File Size", filter: false, value: (row) => sizeText(row.size_bytes) },
    {
      id: "action",
      header: "Action",
      filter: false,
      sortable: false,
      width: 75,
      cell: (row) => (
        <button type="button" className="cc-icon-button" aria-label={`Download ${row.title || row.kind}`} onClick={() => void download(row)}>
          <Download size={16} aria-hidden />
        </button>
      ),
    },
  ];

  return (
    <div>
      {canUpload ? (
        <Card title="Upload Document">
          <FormGrid>
            <SelectField
              label="Type"
              required
              placeholder="Select"
              options={choices(lists, "document_type")}
              value={kind}
              onChange={(event) => setKind(event.target.value)}
            />
            <TextField label="Name" value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} />
            <TextArea label="Notes" rows={1} value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} />
          </FormGrid>
          <FileUpload key={round} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt" maxMb={25} onFiles={setFiles} label="Drop files to upload or Browse" />
          {problem ? (
            <p className="rs-error" role="alert">
              {problem}
            </p>
          ) : null}
          <div className="rs-footer">
            <button type="button" className="cc-btn rs-btn-green" disabled={busy} onClick={() => void upload()}>
              Upload
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={clear}>
              Clear
            </button>
          </div>
        </Card>
      ) : null}
      <Card title="Documents">
        <DataGrid
          label="Documents"
          columns={columns}
          rows={documents.data?.rows ?? []}
          loading={documents.isPending}
          error={documents.error ? messageOf(documents.error) : undefined}
          rowKey={(row) => row.id}
          emptyText="No Records Found."
          defaultPageSize={10}
        />
      </Card>
    </div>
  );
}
