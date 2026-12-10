import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { labelOf } from "../../../../features/records/lists";
import { fetchCycleQuestions } from "../../../../features/resupply/api";
import { fetchNotes, type WorkNote } from "../../../../features/workqueue/api";
import { LoadState } from "../../../components";
import { NOTE_RECORD } from "./notesApi";
import { useManagedOrder } from "./PatientManagement";
import { dateTimeText, shortId, useLists, usePeople } from "./shared";

/**
 * The old Notes tab of a resupply order: "Open Notes" and "Close Notes" panels (type,
 * created by and on, assigned to, the order, reason and subject), then the "Questions
 * Listing" with the patient's answers. `noteId` (from `resupplyNotes/:id`) marks the note
 * just written.
 */
export function OrderNotes({ noteId }: { noteId: string }) {
  const { tenant } = useWorkspace();
  const { cycle } = useManagedOrder();
  const notes = useQuery({
    queryKey: ["classic", "resupply", "notes", tenant.id, cycle.id],
    retry: false,
    queryFn: () => fetchNotes(tenant.id, { record_type: NOTE_RECORD, record_id: cycle.id, limit: 200 }),
  });
  const asked = useQuery({
    queryKey: ["classic", "resupply", "questions", tenant.id, cycle.id],
    retry: false,
    queryFn: () => fetchCycleQuestions(tenant.id, cycle.id),
  });
  const rows = notes.data?.rows ?? [];
  const open = rows.filter((note) => !note.closed_at && note.state !== "closed");
  const closed = rows.filter((note) => note.closed_at || note.state === "closed");
  const answers = asked.data?.answers ?? [];

  return (
    <LoadState loading={notes.isPending} error={notes.error} onRetry={() => void notes.refetch()}>
      {open.length ? <NoteList title="Open Notes" notes={open} expanded noteId={noteId} orderNo={shortId(cycle.id)} /> : null}
      {closed.length ? (
        <NoteList title="Close Notes" notes={closed} expanded={!open.length} noteId={noteId} orderNo={shortId(cycle.id)} />
      ) : null}
      {answers.length ? (
        <details className="rs-panel" open={!rows.length}>
          <summary>Questions Listing</summary>
          <div className="rs-panel-body">
            {answers.map((answer) => (
              <div key={`${answer.question_set_id}-${answer.key}`} style={{ marginBottom: 8 }}>
                <strong style={{ display: "block" }}>{answer.question}</strong>
                <strong>A. </strong>
                <span>{answer.answer}</span>
              </div>
            ))}
          </div>
        </details>
      ) : null}
      {!notes.isPending && !rows.length && !answers.length ? (
        <section className="cc-card">
          <div className="cc-card-body">
            <strong className="rs-error">No Records Found.</strong>
          </div>
        </section>
      ) : null}
    </LoadState>
  );
}

function NoteList({
  title,
  notes,
  expanded,
  noteId,
  orderNo,
}: {
  title: string;
  notes: WorkNote[];
  expanded: boolean;
  noteId: string;
  orderNo: string;
}) {
  const lists = useLists();
  const people = usePeople();
  return (
    <details className="rs-panel" open={expanded}>
      <summary>{title}</summary>
      <div className="rs-panel-body">
        {notes.map((note) => (
          <article key={note.id} className="rs-note" data-current={note.id === noteId} aria-label={`Note ${labelOf(lists, "note_type", note.kind) || "Note"}`}>
            <div className="rs-note-head">
              <strong className="rs-note-type">{labelOf(lists, "note_type", note.kind) || "Note"}</strong>
              <span>
                ( Created By: <strong>{people.name(note.created_by, note.source)}</strong> On: <strong>{dateTimeText(note.created_at)}</strong>{" "}
                Assigned To: <strong>{people.name(note.assigned_to)}</strong> )
              </span>
              <span className="rs-note-tag">Resupply Order</span>
            </div>
            <div>
              <span style={{ marginRight: 16 }}>{orderNo}</span>
              {note.reason ? <small>: {labelOf(lists, "note_reason", note.reason)}</small> : null}
              {note.severity ? <small> ({labelOf(lists, "note_severity", note.severity)})</small> : null}
            </div>
            <p className="rs-note-text">{note.text}</p>
          </article>
        ))}
      </div>
    </details>
  );
}
