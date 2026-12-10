import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchMakerReport } from "../../../../features/compliance/api";
import { messageOf } from "../../../../lib/api";
import { DateField, Dialog, FormGrid, SelectField, TextArea, TextField, useClassicAccess, useClassicToast } from "../../../components";
import { addPatientNote, closePatientNote, NOTE_RECORD, todayIso, useNoteLists, usePeopleNames } from "./data";
import { useRefreshCompliance } from "./actions";

/**
 * The old notes add form, used by the Notes tab's add page and by Manual Follow-Up: Note
 * Type, Assign To, Severity, Note Status, Note Reason, Date Needed, then Note Subject and
 * Note Description. The note is the work queue's note on the patient. Manual Follow-Up
 * also has Report Start Date and Report End Date: with both, saving gets the maker's report
 * for those days (an ad hoc report) and files it with the patient and the order.
 */

interface NoteValues {
  kind: string;
  assignedTo: string;
  severity: string;
  status: string;
  reason: string;
  neededBy: string;
  subject: string;
  text: string;
  reportStart: string;
  reportEnd: string;
}

function useNoteSave(contactId: string) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  return async (values: NoteValues) => {
    try {
      const text = values.subject.trim() ? `${values.subject.trim()}\n${values.text.trim()}` : values.text.trim();
      const note = await addPatientNote(tenant.id, {
        record_type: NOTE_RECORD,
        record_id: contactId,
        text,
        ...(values.kind ? { kind: values.kind } : {}),
        ...(values.reason ? { reason: values.reason } : {}),
        ...(values.severity ? { severity: values.severity } : {}),
        ...(values.neededBy ? { needed_by: values.neededBy } : {}),
        assigned_to: values.assignedTo || null,
      });
      if (values.status === "C") await closePatientNote(tenant.id, note.id);
      toast.success("Notes added successfully.");
      await refresh();
      return true;
    } catch (caught) {
      toast.error(messageOf(caught));
      return false;
    }
  };
}

function NoteFields({
  values,
  set,
  error,
  followUp,
}: {
  values: NoteValues;
  set: (patch: Partial<NoteValues>) => void;
  error: string;
  followUp?: boolean;
}) {
  const lists = useNoteLists();
  const people = usePeopleNames();
  return (
    <>
      <FormGrid>
        <SelectField label="Note Type" placeholder="Select" options={lists.options("note_type")} value={values.kind} onChange={(event) => set({ kind: event.target.value })} />
        <SelectField
          label="Assign To"
          placeholder="Select"
          options={people.list.map((person) => ({ value: person.id, label: person.name }))}
          value={values.assignedTo}
          onChange={(event) => set({ assignedTo: event.target.value })}
        />
        <SelectField label="Severity" placeholder="Select" options={lists.options("note_severity")} value={values.severity} onChange={(event) => set({ severity: event.target.value })} />
        <SelectField
          label="Note Status"
          options={lists.options("note_status").length ? lists.options("note_status") : [
            { value: "O", label: "Open" },
            { value: "C", label: "Closed" },
          ]}
          value={values.status}
          onChange={(event) => set({ status: event.target.value })}
        />
        <SelectField label="Note Reason" placeholder="Select" options={lists.options("note_reason")} value={values.reason} onChange={(event) => set({ reason: event.target.value })} />
        <DateField label="Date Needed" min={todayIso()} value={values.neededBy} onChange={(event) => set({ neededBy: event.target.value })} />
        {followUp ? (
          <>
            <DateField label="Report Start Date" max={values.reportEnd || todayIso()} value={values.reportStart} onChange={(event) => set({ reportStart: event.target.value })} />
            <DateField label="Report End Date" min={values.reportStart} max={todayIso()} value={values.reportEnd} onChange={(event) => set({ reportEnd: event.target.value })} />
          </>
        ) : null}
        <TextField label="Note Subject" maxLength={200} value={values.subject} onChange={(event) => set({ subject: event.target.value })} />
      </FormGrid>
      <TextArea label="Note Description" required rows={5} maxLength={3800} value={values.text} error={error} onChange={(event) => set({ text: event.target.value })} />
    </>
  );
}

const EMPTY: NoteValues = { kind: "", assignedTo: "", severity: "", status: "O", reason: "", neededBy: "", subject: "", text: "", reportStart: "", reportEnd: "" };

/** The Notes tab's add page. */
export function AddNoteForm({ contactId, onDone }: { contactId: string; onDone: () => void }) {
  const access = useClassicAccess();
  const save = useNoteSave(contactId);
  const [values, setValues] = useState<NoteValues>(EMPTY);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!values.text.trim()) return setError("Notes is a required field.");
    setError("");
    setBusy(true);
    const ok = await save(values);
    setBusy(false);
    if (ok) onDone();
  };
  return (
    <form
      className="cc-card"
      style={{ padding: 12 }}
      aria-label="Add Notes"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <NoteFields values={values} set={(patch) => setValues((current) => ({ ...current, ...patch }))} error={error} />
      <div className="ccm-footer-buttons">
        <button type="submit" className="cc-btn ccm-green" disabled={busy || !access.canWrite("workqueue.change")}>
          Save
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/** The old Manual Follow-Up dialog: a closed follow-up note, and the ad hoc report its
 *  dates ask of the maker's system (the API's own answer shows when it is not set up). */
export function ManualFollowUpDialog({ contactId, deviceId, onClose }: { contactId: string; deviceId: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const lists = useNoteLists();
  const save = useNoteSave(contactId);
  const adHoc = lists.options("note_type").find((option) => option.value === "CMPLADHOC")?.value ?? "";
  const [values, setValues] = useState<NoteValues>({ ...EMPTY, status: "C" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const shown = { ...values, kind: values.kind || adHoc };
  const submit = async () => {
    if (!shown.text.trim()) return setError("Notes is a required field.");
    if (Boolean(shown.reportStart) !== Boolean(shown.reportEnd)) return setError("Give both report dates, or neither.");
    setError("");
    setBusy(true);
    const ok = await save(shown);
    if (ok && shown.reportStart && shown.reportEnd) {
      try {
        await fetchMakerReport(tenant.id, deviceId, shown.reportStart, shown.reportEnd);
        toast.success("Report saved to the patient's documents.");
      } catch (caught) {
        toast.error(messageOf(caught));
      }
    }
    setBusy(false);
    if (ok) onClose();
  };
  return (
    <Dialog
      title="Manual Follow-Up"
      width={760}
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn ccm-green" disabled={busy || !access.canWrite("compliance.change")} onClick={() => void submit()}>
          Save
        </button>
      }
    >
      <NoteFields values={shown} set={(patch) => setValues((current) => ({ ...current, ...patch }))} error={error} followUp />
    </Dialog>
  );
}
