import {
  addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost,
  closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost,
  type WorkNoteBody,
} from "@connect/api-contracts";

import { guarded } from "../../../../lib/access";

/**
 * The resupply notes the old Contact Patient and Workflow Status forms wrote: a work-queue
 * note on the cycle with its type, reason, severity and who it is assigned to, closed at
 * once when the old form's "Note Status" was Closed. The feature helper
 * (`features/workqueue/api.ts`) sends the words only, so these call the generated client.
 */

/** Notes about a resupply cycle use this record type, as the new UI's cycle page does. */
export const NOTE_RECORD = "resupply_cycle";

export interface ResupplyNote {
  cycleId: string;
  subject: string;
  description: string;
  kind: string;
  reason: string;
  severity: string;
  assignedTo: string;
  /** "C" closes the note once written, like the old "Closed" status. */
  status: string;
}

export function noteText(subject: string, description: string): string {
  return [subject.trim(), description.trim()].filter(Boolean).join("\n");
}

export async function addResupplyNote(tenantId: string, note: ResupplyNote) {
  const body: WorkNoteBody = { record_type: NOTE_RECORD, record_id: note.cycleId, text: noteText(note.subject, note.description) };
  if (note.kind) body.kind = note.kind;
  if (note.reason) body.reason = note.reason;
  if (note.severity) body.severity = note.severity;
  if (note.assignedTo) body.assigned_to = note.assignedTo;
  const saved = await guarded("workqueue.change", "writing notes", () => addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenantId, body));
  if (note.status === "C") {
    return guarded("workqueue.change", "closing notes", () => closeWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdClosePost(tenantId, saved.id));
  }
  return saved;
}
