import { FormGrid, SelectField, TextArea, TextField } from "../../../components";
import { choices, useLists, usePeople } from "./shared";

/** The old note form's values (`notes-add-page`): type, assignee, severity, status, reason,
 *  subject and description. */
export interface NoteDraft {
  kind: string;
  assignedTo: string;
  severity: string;
  status: string;
  reason: string;
  subject: string;
  description: string;
}

export const emptyNote = (over: Partial<NoteDraft> = {}): NoteDraft => ({
  kind: "CPN",
  assignedTo: "",
  severity: "N",
  status: "C",
  reason: "",
  subject: "",
  description: "",
  ...over,
});

/** The note fields in the old order. Subject and description are required when `required`. */
export function NoteFields({
  value,
  onChange,
  required,
  errors = {},
  disabled,
}: {
  value: NoteDraft;
  onChange: (next: NoteDraft) => void;
  required?: boolean;
  errors?: Partial<Record<keyof NoteDraft, string>>;
  disabled?: boolean;
}) {
  const lists = useLists();
  const people = usePeople();
  const set = (patch: Partial<NoteDraft>) => onChange({ ...value, ...patch });
  return (
    <>
      <FormGrid>
        <SelectField
          label="Note Type"
          placeholder="Select"
          options={choices(lists, "note_type")}
          value={value.kind}
          disabled={disabled}
          onChange={(event) => set({ kind: event.target.value })}
        />
        <SelectField
          label="Assign To"
          placeholder="Select"
          options={people.members.map((member) => ({ value: member.user_id, label: member.full_name || member.email }))}
          value={value.assignedTo}
          disabled={disabled}
          onChange={(event) => set({ assignedTo: event.target.value })}
        />
        <SelectField
          label="Severity"
          placeholder="Select"
          options={choices(lists, "note_severity")}
          value={value.severity}
          disabled={disabled}
          onChange={(event) => set({ severity: event.target.value })}
        />
        <SelectField
          label="Note Status"
          options={choices(lists, "note_status").length ? choices(lists, "note_status") : [
            { value: "O", label: "Open" },
            { value: "C", label: "Closed" },
          ]}
          value={value.status}
          disabled={disabled}
          onChange={(event) => set({ status: event.target.value })}
        />
        <SelectField
          label="Note Reason"
          placeholder="Select"
          options={choices(lists, "note_reason")}
          value={value.reason}
          disabled={disabled}
          onChange={(event) => set({ reason: event.target.value })}
        />
      </FormGrid>
      <TextField
        label="Note Subject"
        required={required}
        maxLength={200}
        value={value.subject}
        error={errors.subject}
        disabled={disabled}
        onChange={(event) => set({ subject: event.target.value })}
      />
      <TextArea
        label="Note Description"
        required={required}
        rows={3}
        maxLength={3500}
        value={value.description}
        error={errors.description}
        disabled={disabled}
        onChange={(event) => set({ description: event.target.value })}
      />
    </>
  );
}

/** Checks the required subject and description. */
export function noteErrors(note: NoteDraft): Partial<Record<keyof NoteDraft, string>> {
  const errors: Partial<Record<keyof NoteDraft, string>> = {};
  if (!note.subject.trim()) errors.subject = "Note Subject is Required";
  if (!note.description.trim()) errors.description = "Note Description is Required";
  return errors;
}
