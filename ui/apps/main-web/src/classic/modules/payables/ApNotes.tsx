import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { addNote, fetchNotes } from "../../../features/payables/invoiceApi";
import { useWho } from "../../../features/records/people";
import { messageOf } from "../../../lib/api";
import { LoadState, TextArea, useClassicAccess, useClassicToast } from "../../components";
import { ErrorLine, usDate, useTenantId } from "./shared";

/** The notes of a facility or an incoming invoice, newest first, and a box to add one.
 *  Notes are only added, never changed. */
export function NotesPanel({ kind, id }: { kind: "vendor" | "bill"; id: string }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const who = useWho();
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const notes = useQuery({ queryKey: ["classic", "ap", "notes", tenantId, kind, id], retry: false, queryFn: () => fetchNotes(tenantId, kind, id) });
  const rows = [...(notes.data ?? [])].sort((a, b) => b.at.localeCompare(a.at));

  const save = async () => {
    if (!text.trim()) {
      setError("Note is required.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await addNote(tenantId, kind, id, text);
      setText("");
      toast.success("Note added.");
      void notes.refetch();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ap-detail" aria-label="Notes">
      {access.canWrite("payables.change") ? (
        <>
          <TextArea label="Add Note" value={text} onChange={(event) => setText(event.target.value)} />
          <ErrorLine text={error} />
          <div className="ap-actions">
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save()}>
              Save Note
            </button>
          </div>
        </>
      ) : null}
      <LoadState loading={notes.isPending} error={notes.error} onRetry={() => void notes.refetch()}>
        <table className="ap-table">
          <thead>
            <tr>
              <th>Date</th>
              <th>By</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((note) => (
              <tr key={note.id}>
                <td>{usDate(note.at)}</td>
                <td>{who(note.by_user)}</td>
                <td>{note.text}</td>
              </tr>
            ))}
            {!rows.length ? (
              <tr>
                <td colSpan={3}>No notes yet.</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </LoadState>
    </section>
  );
}
