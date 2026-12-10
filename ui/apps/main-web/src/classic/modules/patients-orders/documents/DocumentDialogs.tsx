import { useMutation, useQuery } from "@tanstack/react-query";
import { Copy, TriangleAlert, X } from "lucide-react";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContacts } from "../../../../features/contacts/api";
import { downloadDocument, linkDocument, readBase64, saveDocument, uploadDocument, UPLOAD_TYPES, type StoredDocument } from "../../../../features/documents/api";
import { emailDocument, moveDocument } from "../../../../features/documents/manage";
import { fetchOrders } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { Dialog, FileUpload, SelectField, TextArea, TextField, useClassicToast } from "../../../components";
import { lastFirst, mdy } from "../shared/format";
import { useLists } from "../shared/lookups";

/**
 * The old Document Management dialogs: Upload File, Copy/Move, Mail, Change Document Type,
 * Rename and the Warning box; and the viewer on the right of the list.
 */

export interface Owner {
  type: "contact" | "order";
  id: string;
  label: string;
}

export const OWNER_LABEL: Record<string, string> = { contact: "Patient Document", order: "Order Document" };

/** A patient picked by typing part of the name, then choosing. */
export function PatientPicker({ value, onChange, label = "Patient", required }: { value: Owner | null; onChange: (owner: Owner | null) => void; label?: string; required?: boolean }) {
  const { tenant } = useWorkspace();
  const [q, setQ] = useState(value?.label ?? "");
  const [open, setOpen] = useState(false);
  const found = useQuery({
    queryKey: ["classic", "po", "patient-pick", tenant.id, q],
    enabled: open && q.trim().length >= 2,
    retry: false,
    queryFn: () => fetchContacts(tenant.id, { q: q.trim(), limit: 10 }),
  });
  return (
    <div className="po-picker">
      <TextField
        label={label}
        required={required}
        placeholder="Type at least 2 letters"
        value={q}
        autoComplete="off"
        onChange={(event) => {
          setQ(event.target.value);
          setOpen(true);
          if (value) onChange(null);
        }}
      />
      {open && q.trim().length >= 2 ? (
        <ul className="po-suggest" role="listbox" aria-label={`${label} suggestions`}>
          {(found.data?.rows ?? []).map((contact) => (
            <li key={contact.id}>
              <button
                type="button"
                role="option"
                aria-selected={value?.id === contact.id}
                onClick={() => {
                  const text = `${lastFirst(contact)}${contact.dob ? ` (${mdy(contact.dob)})` : ""}`;
                  setQ(text);
                  setOpen(false);
                  onChange({ type: "contact", id: contact.id, label: text });
                }}
              >
                {lastFirst(contact)} {contact.dob ? <span className="cc-field-hint">{mdy(contact.dob)}</span> : null}
              </button>
            </li>
          ))}
          {found.data && found.data.rows.length === 0 ? <li className="cc-field-hint">No patient found.</li> : null}
        </ul>
      ) : null}
    </div>
  );
}

/** The patient's orders as dropdown choices. */
export function useOrderOptions(contactId: string | null | undefined) {
  const { tenant } = useWorkspace();
  const orders = useQuery({
    queryKey: ["classic", "po", "doc-orders", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId!, limit: 200 }),
  });
  return (orders.data?.rows ?? []).map((order) => ({ value: order.id, label: `${order.number} - ${order.order_type}` }));
}

export function UploadDocumentDialog({ patient, order, onClose, onDone }: { patient: Owner | null; order: Owner | null; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const [ownerType, setOwnerType] = useState<"contact" | "order">(order ? "order" : "contact");
  const [kind, setKind] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState("");
  const owner = ownerType === "order" ? order : patient;
  const upload = useMutation({
    mutationFn: async () => {
      for (const file of files) {
        await uploadDocument(tenant.id, {
          owner_type: owner!.type,
          owner_id: owner!.id,
          kind,
          title: file.name,
          content_type: file.type || "application/pdf",
          data: await readBase64(file),
        });
      }
    },
    onSuccess: () => {
      toast.success("Document uploaded successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Upload File"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={upload.isPending}
            onClick={() => {
              if (!kind) setError("Document Type is required.");
              else if (files.length === 0) setError("Please choose a file to upload.");
              else upload.mutate();
            }}
          >
            Upload
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <SelectField
        label="Type"
        options={[{ value: "contact", label: OWNER_LABEL.contact! }, ...(order ? [{ value: "order", label: OWNER_LABEL.order! }] : [])]}
        value={ownerType}
        onChange={(event) => setOwnerType(event.target.value as "contact" | "order")}
      />
      <p>
        <strong>{ownerType === "order" ? "Order" : "Patient"}:</strong> {owner?.label}
      </p>
      <SelectField label="Document Type" required placeholder="Select" options={lists.optionsOf("document_type")} value={kind} onChange={(event) => setKind(event.target.value)} />
      <FileUpload accept={UPLOAD_TYPES.join(",")} maxMb={25} onFiles={setFiles} />
      {files.length ? <p className="cc-field-hint">{files.map((file) => file.name).join(", ")}</p> : null}
      {error ? (
        <p className="cc-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </Dialog>
  );
}

export function CopyMoveDialog({ documents, onClose, onDone }: { documents: StoredDocument[]; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [type, setType] = useState<"contact" | "order">("contact");
  const [patient, setPatient] = useState<Owner | null>(null);
  const [orderId, setOrderId] = useState("");
  const [note, setNote] = useState("");
  const orderOptions = useOrderOptions(patient?.id);
  const targetId = type === "order" ? orderId : (patient?.id ?? "");
  const copy = useMutation({
    mutationFn: () => Promise.all(documents.map((document) => linkDocument(tenant.id, document.id, type, targetId))),
    onSuccess: () => {
      toast.success("Document copied successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const move = useMutation({
    mutationFn: () => Promise.all(documents.map((document) => moveDocument(tenant.id, document.id, type, targetId, note.trim()))),
    onSuccess: () => {
      toast.success("Document moved successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Copy/Move"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!targetId || copy.isPending} onClick={() => copy.mutate()}>
            Copy
          </button>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!targetId || move.isPending} onClick={() => move.mutate()}>
            Move
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>
        {documents.length} document(s) selected. Copy keeps the document where it is and also shows it on the chosen record; Move takes it to the chosen record, and
        its history keeps where it was.
      </p>
      <SelectField
        label="Type"
        options={[
          { value: "contact", label: OWNER_LABEL.contact! },
          { value: "order", label: OWNER_LABEL.order! },
        ]}
        value={type}
        onChange={(event) => setType(event.target.value as "contact" | "order")}
      />
      <PatientPicker value={patient} onChange={setPatient} required />
      {type === "order" ? (
        <SelectField label="Order Number" required placeholder="Select" options={orderOptions} value={orderId} onChange={(event) => setOrderId(event.target.value)} />
      ) : null}
      <TextField label="Note (for Move)" maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
    </Dialog>
  );
}

/** The old "Mail" tool: the chosen documents' files emailed to one address, each kept in
 *  the document's history. The organization's mail service answers when it is not set up. */
export function MailDialog({ documents, onClose }: { documents: StoredDocument[]; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [to, setTo] = useState("");
  const [subject, setSubject] = useState(documents.length === 1 ? (documents[0]!.title || "Document") : "Documents");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const send = useMutation({
    mutationFn: async () => {
      for (const document of documents) await emailDocument(tenant.id, document.id, to.trim(), subject.trim(), message.trim());
    },
    onSuccess: () => {
      toast.success("Mail sent successfully.");
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Mail"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={send.isPending}
            onClick={() => {
              if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to.trim())) return setError("Enter a valid email address.");
              setError("");
              send.mutate();
            }}
          >
            Send
          </button>
        </>
      }
    >
      <p>{documents.length} document(s) will be sent, one email each.</p>
      <TextField label="To" required type="email" error={error} value={to} onChange={(event) => setTo(event.target.value)} />
      <TextField label="Subject" maxLength={200} value={subject} onChange={(event) => setSubject(event.target.value)} />
      <TextArea label="Message" rows={3} maxLength={2000} value={message} onChange={(event) => setMessage(event.target.value)} />
    </Dialog>
  );
}

export function ChangeDocumentDialog({ document, mode, onClose, onDone }: { document: StoredDocument; mode: "type" | "rename"; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const [kind, setKind] = useState(document.kind);
  const [title, setTitle] = useState(document.title);
  const save = useMutation({
    mutationFn: () => saveDocument(tenant.id, document.id, kind, title.trim()),
    onSuccess: () => {
      toast.success("Record updated successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const invalid = mode === "type" ? !kind || kind === document.kind : !title.trim() || title.trim() === document.title;
  return (
    <Dialog
      title={mode === "type" ? "Change Document Type" : "Rename"}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={invalid || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      {mode === "type" ? (
        <SelectField label="Document Type" required placeholder="Select" options={lists.optionsOf("document_type")} value={kind} onChange={(event) => setKind(event.target.value)} />
      ) : (
        <TextField label="File Name" required value={title} onChange={(event) => setTitle(event.target.value)} />
      )}
    </Dialog>
  );
}

/** The old "Warning" box: a message, an optional list that can be copied, and OK. */
export function DocumentTypeWarning({ message, items = [], onClose }: { message: string; items?: string[]; onClose: () => void }) {
  return (
    <Dialog
      title="Warning"
      onClose={onClose}
      actions={
        <>
          {items.length ? (
            <button type="button" className="cc-icon-button" aria-label="Copy" title="Copy" onClick={() => void navigator.clipboard?.writeText(items.join("\n"))}>
              <Copy size={16} aria-hidden />
            </button>
          ) : null}
          <span style={{ flex: 1 }} />
          <button type="button" className="cc-btn cc-btn-accent" onClick={onClose}>
            OK
          </button>
        </>
      }
    >
      <p className="cc-alert" data-tone="warning">
        <TriangleAlert size={16} aria-hidden /> {message}
      </p>
      {items.length ? (
        <ul>
          {items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
    </Dialog>
  );
}

/** The viewer on the right of the list: a PDF in a frame, an image as an image. */
export function DocumentPreview({ document, onClose }: { document: StoredDocument; onClose?: () => void }) {
  const { tenant } = useWorkspace();
  const file = useQuery({
    queryKey: ["classic", "po", "doc-file", tenant.id, document.id, document.version],
    retry: false,
    queryFn: () => downloadDocument(tenant.id, document.id),
  });
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!file.data) return undefined;
    const bytes = Uint8Array.from(atob(file.data.data), (char) => char.charCodeAt(0));
    const made = URL.createObjectURL(new Blob([bytes], { type: file.data.content_type }));
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file.data]);
  const type = file.data?.content_type ?? document.content_type;
  return (
    <section className="po-doc-preview" aria-label={`Preview of ${document.title}`}>
      {onClose ? (
        <button type="button" className="cc-icon-button po-doc-close" aria-label="Close" title="Close" onClick={onClose}>
          <X size={16} aria-hidden />
        </button>
      ) : null}
      {file.isPending ? <p className="cc-loading">Loading…</p> : null}
      {file.error ? <p className="cc-alert" data-tone="error">{messageOf(file.error)}</p> : null}
      {url && type.startsWith("image/") ? <img src={url} alt={document.title} /> : null}
      {url && !type.startsWith("image/") ? <iframe title={document.title} src={url} /> : null}
    </section>
  );
}
