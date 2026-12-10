import { addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost, closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost } from "@connect/api-contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, FileText, Pencil, Pin } from "lucide-react";
import { useState, type ReactNode } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { correctNote, fetchNotes, setPinned, type WorkNote } from "../../../../features/workqueue/api";
import { guarded } from "../../../../lib/access";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DateField, Dialog, FormGrid, LoadState, SelectField, TextArea, useClassicAccess, useClassicToast } from "../../../components";
import { mdyTime } from "./format";
import { useLists, usePeople } from "./lookups";

/**
 * The old Notes panel (patient, order, PAR and Rx/CMN notes): an "Add Note" button, then
 * "Open Notes" and "Closed Notes" sections, each note with its type, who wrote it and when,
 * who it is assigned to, and the text. Notes are the work queue's notes on any record.
 */

export interface NoteRecord {
  /** The work queue's record type: "contact", "order", "authorization", "paper", ... */
  type: string;
  id: string;
  /** Shown as the note's tag, as the old notes showed "Patient Note" or "Order Note". */
  tag: string;
}

const addNote = (tenantId: string, body: Parameters<typeof addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost>[1]) =>
  guarded("workqueue.change", "writing notes", () => addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenantId, body));

const closeNote = (tenantId: string, id: string) =>
  guarded("workqueue.change", "closing notes", () => closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost(tenantId, id));

export function useRecordNotes(records: NoteRecord[]) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "po", "notes", tenant.id, records.map((record) => `${record.type}:${record.id}`).join(",")],
    retry: false,
    queryFn: async () => {
      const pages = await Promise.all(
        records.map((record) =>
          fetchNotes(tenant.id, { record_type: record.type, record_id: record.id, limit: 200 }).then((page) =>
            page.rows.map((note) => ({ note, record })),
          ),
        ),
      );
      return pages.flat().sort((a, b) => b.note.created_at.localeCompare(a.note.created_at));
    },
  });
}

export function AddNoteDialog({ records, onClose, onSaved }: { records: NoteRecord[]; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const people = usePeople();
  const [target, setTarget] = useState(0);
  const [kind, setKind] = useState("");
  const [reason, setReason] = useState("");
  const [severity, setSeverity] = useState("");
  const [assigned, setAssigned] = useState("");
  const [neededBy, setNeededBy] = useState("");
  const [pinned, setPinnedFlag] = useState(false);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const save = useMutation({
    mutationFn: () => {
      const record = records[target]!;
      return addNote(tenant.id, {
        record_type: record.type,
        record_id: record.id,
        text: text.trim(),
        kind,
        reason,
        severity,
        pinned,
        assigned_to: assigned || null,
        needed_by: neededBy,
      });
    },
    onSuccess: () => {
      toast.success("Note saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    if (!text.trim()) {
      setError("Note is required.");
      return;
    }
    save.mutate();
  };
  return (
    <Dialog
      title="Add Note"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        {records.length > 1 ? (
          <SelectField
            label="Note For"
            options={records.map((record, index) => ({ value: String(index), label: record.tag }))}
            value={String(target)}
            onChange={(event) => setTarget(Number(event.target.value))}
          />
        ) : null}
        <SelectField label="Note Type" placeholder="Select" options={lists.optionsOf("note_type")} value={kind} onChange={(event) => setKind(event.target.value)} />
        <SelectField label="Reason" placeholder="Select" options={lists.optionsOf("note_reason")} value={reason} onChange={(event) => setReason(event.target.value)} />
        <SelectField label="Severity" placeholder="Select" options={lists.optionsOf("note_severity")} value={severity} onChange={(event) => setSeverity(event.target.value)} />
        <SelectField label="Assigned To" placeholder="Select" options={people.options} value={assigned} onChange={(event) => setAssigned(event.target.value)} />
        <DateField label="Needed By" value={neededBy} onChange={(event) => setNeededBy(event.target.value)} />
        <Checkbox label="Pin to top" checked={pinned} onChange={(event) => setPinnedFlag(event.target.checked)} />
      </FormGrid>
      <TextArea
        label="Note"
        required
        rows={5}
        value={text}
        error={error}
        onChange={(event) => {
          setText(event.target.value);
          setError("");
        }}
      />
    </Dialog>
  );
}

function NoteCard({ note, tag, canChange, onChanged }: { note: WorkNote; tag: string; canChange: boolean; onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const people = usePeople();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(note.text);
  const run = useMutation({
    mutationFn: (what: "save" | "close" | "pin") =>
      what === "save" ? correctNote(tenant.id, note.id, text.trim()) : what === "close" ? closeNote(tenant.id, note.id) : setPinned(tenant.id, note.id, !note.pinned),
    onSuccess: (_found, what) => {
      toast.success(what === "close" ? "Note closed successfully." : "Note saved successfully.");
      setEditing(false);
      onChanged();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const open = note.state !== "closed";
  return (
    <article className="po-note" data-state={note.state} aria-label={`Note ${lists.labelOf("note_type", note.kind) || "General"}`}>
      <header className="po-note-head">
        <span className="po-note-icon">
          <FileText size={16} aria-hidden />
        </span>
        <strong className="po-note-type">{lists.labelOf("note_type", note.kind) || "General"}</strong>
        <span className="po-note-info">
          ( Created By: <b>{people.nameOf(note.created_by) || note.source || "System"}</b> On: <b>{mdyTime(note.created_at)}</b> Assigned To:{" "}
          <b>{people.nameOf(note.assigned_to) || "-"}</b> )
        </span>
        <span className="po-note-tag">{tag}</span>
        {note.pinned ? <Pin size={14} aria-label="Pinned" /> : null}
        {canChange && open ? (
          <>
            <button type="button" className="cc-icon-button" aria-label="Edit Note" title="Edit Note" onClick={() => setEditing(!editing)}>
              <Pencil size={14} aria-hidden />
            </button>
            <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => run.mutate("pin")}>
              {note.pinned ? "Unpin" : "Pin"}
            </button>
            <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => run.mutate("close")}>
              Close Note
            </button>
          </>
        ) : null}
      </header>
      <div className="po-note-body">
        <dl className="po-facts">
          {note.reason ? (
            <div>
              <dt>Reason</dt>
              <dd>{lists.labelOf("note_reason", note.reason)}</dd>
            </div>
          ) : null}
          {note.severity ? (
            <div>
              <dt>Severity</dt>
              <dd>{lists.labelOf("note_severity", note.severity)}</dd>
            </div>
          ) : null}
          {note.needed_by ? (
            <div>
              <dt>Needed By</dt>
              <dd>{note.needed_by}</dd>
            </div>
          ) : null}
          {note.closed_at ? (
            <div>
              <dt>Closed On</dt>
              <dd>
                {mdyTime(note.closed_at)} {people.nameOf(note.closed_by)}
              </dd>
            </div>
          ) : null}
        </dl>
        {editing ? (
          <div>
            <TextArea label="Note" rows={4} value={text} onChange={(event) => setText(event.target.value)} />
            <button type="button" className="cc-btn" disabled={!text.trim() || run.isPending} onClick={() => run.mutate("save")}>
              Save
            </button>{" "}
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        ) : (
          <p className="po-note-text">{note.text}</p>
        )}
      </div>
    </article>
  );
}

function Section({ title, count, defaultOpen, children }: { title: string; count: number; defaultOpen: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section className="po-panel" aria-label={title}>
      <button type="button" className="po-panel-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
        <span>
          {title} ({count})
        </span>
      </button>
      {open ? <div className="po-panel-body">{children}</div> : null}
    </section>
  );
}

/** The whole Notes tab for one or more records (a patient's tab also shows its orders' notes). */
export function RecordNotes({ records, hideAdd = false }: { records: NoteRecord[]; hideAdd?: boolean }) {
  const access = useClassicAccess();
  const client = useQueryClient();
  const notes = useRecordNotes(records);
  const [adding, setAdding] = useState(false);
  const canChange = access.canWrite("workqueue.change");
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "notes"] });
  const all = notes.data ?? [];
  const open = all.filter((entry) => entry.note.state !== "closed").sort((a, b) => Number(b.note.pinned) - Number(a.note.pinned));
  const closed = all.filter((entry) => entry.note.state === "closed");
  return (
    <div className="po-notes">
      {!hideAdd && canChange ? (
        <div className="po-toolbar">
          <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
            Add Note
          </button>
        </div>
      ) : null}
      <LoadState loading={notes.isPending} error={notes.error} onRetry={() => void notes.refetch()}>
        {all.length === 0 ? (
          <div className="cc-card po-empty">
            <strong>No notes found.</strong>
          </div>
        ) : (
          <>
            {open.length ? (
              <Section title="Open Notes" count={open.length} defaultOpen>
                {open.map(({ note, record }) => (
                  <NoteCard key={note.id} note={note} tag={record.tag} canChange={canChange} onChanged={refresh} />
                ))}
              </Section>
            ) : null}
            {closed.length ? (
              <Section title="Closed Notes" count={closed.length} defaultOpen={false}>
                {closed.map(({ note, record }) => (
                  <NoteCard key={note.id} note={note} tag={record.tag} canChange={false} onChanged={refresh} />
                ))}
              </Section>
            ) : null}
          </>
        )}
      </LoadState>
      {adding ? <AddNoteDialog records={records} onClose={() => setAdding(false)} onSaved={refresh} /> : null}
    </div>
  );
}
