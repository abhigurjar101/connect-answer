import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addBlock, changeBlock, removeBlock, type Block, type Resource } from "../../../../features/scheduling/api";
import { addHourException } from "../../../../features/scheduling/routesApi";
import { messageOf } from "../../../../lib/api";
import { Dialog } from "../../../components/Dialog";
import { Checkbox, DateField, SelectField, TextArea, TextField } from "../../../components/Fields";
import { useClassicToast } from "../../../components/Toasts";
import type { Branch } from "../../../../features/workspace/api";
import { dateText, localOf, shiftDay, timeText, useListOptions, useTypes, withReason, zonedToIso } from "./shared";

/**
 * The old resource working-hour event dialog ("Add Event"), opened from an empty calendar
 * cell, and the card of an event already on the calendar (holidays and time off).
 *
 * Events in the new API: "Working Hours" is a one-day change to the resource's hours, which
 * may be kept for one appointment booking type and take its own number of bookings per
 * slot; "Break" and "Leave" are time off. The event word, then the event reason, is kept at
 * the front of the time off's reason so the calendar can colour it. "Repeat" adds the same
 * event every day or every week until a last day; editing moves time off to other times.
 */

/** The most events one Repeat adds. */
export const MAX_REPEATS = 60;

/** The days an event repeats on: the first day, then every `every` days up to `until`. */
export function repeatDays(first: string, every: number, until: string): string[] {
  const days: string[] = [];
  for (let day = first; day <= until && days.length < MAX_REPEATS; day = shiftDay(day, every)) days.push(day);
  return days;
}

/** Days between two ISO days. */
const span = (from: string, to: string) => Math.round((Date.parse(`${to}T12:00:00Z`) - Date.parse(`${from}T12:00:00Z`)) / 86_400_000);

export const EVENTS = [
  { value: "working", label: "Working Hours" },
  { value: "break", label: "Break" },
  { value: "leave", label: "Leave" },
];

export function eventOf(block: Block): "break" | "leave" | "holiday" {
  if (block.kind === "holiday") return "holiday";
  return /^break\b/i.test(block.reason) ? "break" : "leave";
}

export interface EventDraft {
  resourceId: string;
  day: string;
  starts: string;
  ends: string;
}

export function AddEventDialog({
  draft,
  resources,
  branches,
  onClose,
}: {
  draft: EventDraft;
  resources: Resource[];
  branches: Branch[];
  onClose: (done: boolean) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const [resource, setResource] = useState(draft.resourceId);
  const [branch, setBranch] = useState(resources.find((item) => item.id === draft.resourceId)?.branch_id ?? "");
  const [event, setEvent] = useState("leave");
  const [startDay, setStartDay] = useState(draft.day);
  const [starts, setStarts] = useState(draft.starts);
  const [endDay, setEndDay] = useState(draft.day);
  const [ends, setEnds] = useState(draft.ends);
  const [note, setNote] = useState("");
  const [bookingType, setBookingType] = useState("");
  const [eventReason, setEventReason] = useState("");
  const [maxPerSlot, setMaxPerSlot] = useState("");
  const [repeat, setRepeat] = useState(false);
  const [every, setEvery] = useState("7");
  const [until, setUntil] = useState(draft.day);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const types = useTypes().filter((item) => item.active);
  const reasons = useListOptions("scheduling", "event_reason");
  const reasonLabel = reasons.find((item) => item.value === eventReason)?.label ?? "";
  const working = event === "working";

  const save = async () => {
    const next: Record<string, string> = {};
    if (!resource) next.resource = "Resource is required.";
    if (!startDay) next.startDay = "Start Date is required.";
    if (!starts) next.starts = "Start Time is required.";
    if (!endDay) next.endDay = "End Date is required.";
    if (!ends) next.ends = "End Time is required.";
    if (startDay && endDay && starts && ends && `${endDay}T${ends}` <= `${startDay}T${starts}`) next.ends = "End must be after the start.";
    if (working && startDay !== endDay) next.endDay = "Working hours are changed one day at a time.";
    const seats = maxPerSlot.trim() ? Number(maxPerSlot) : null;
    if (working && seats !== null && (!Number.isInteger(seats) || seats < 1 || seats > 100)) next.maxPerSlot = "Max Booking Per Slot is 1 to 100.";
    if (repeat && (!until || until < startDay)) next.until = "Repeat Until must be on or after the Start Date.";
    setErrors(next);
    if (Object.keys(next).length) return;
    const days = repeat ? repeatDays(startDay, Number(every), until) : [startDay];
    const length = span(startDay, endDay);
    setBusy(true);
    try {
      for (const day of days) {
        if (working) {
          await addHourException(tenant.id, "resources", resource, {
            day,
            stretches: [{ starts, ends }],
            reason: withReason(reasonLabel, note),
            capacity: seats,
            type_ids: bookingType ? [bookingType] : [],
          });
        } else {
          const label = EVENTS.find((item) => item.value === event)!.label;
          await addBlock(tenant.id, {
            kind: "time_off",
            resource_id: resource,
            branch_id: branch || null,
            starts_at: zonedToIso(`${day}T${starts}`),
            ends_at: zonedToIso(`${shiftDay(day, length)}T${ends}`),
            reason: withReason(label, withReason(reasonLabel, note)),
          });
        }
      }
      toast.success(days.length > 1 ? `${days.length} events saved successfully.` : "Event saved successfully.");
      await client.invalidateQueries({ queryKey: ["classic", "calendar"] });
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Add Event"
      onClose={() => onClose(false)}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onClose(false)}>
            Close
          </button>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <div className="cc-form">
        <SelectField
          label="Resource"
          required
          placeholder="Select"
          options={resources.filter((item) => item.active).map((item) => ({ value: item.id, label: item.name }))}
          value={resource}
          onChange={(change) => setResource(change.target.value)}
          error={errors.resource}
        />
        <SelectField
          label="Branch"
          placeholder="Select"
          options={branches.map((item) => ({ value: item.id, label: item.name }))}
          value={branch}
          onChange={(change) => setBranch(change.target.value)}
        />
        <SelectField
          label="Appointment Booking Type"
          placeholder="Any"
          options={types.map((item) => ({ value: item.id, label: item.name }))}
          value={working ? bookingType : ""}
          disabled={!working}
          hint={working ? undefined : "For working hours only."}
          onChange={(change) => setBookingType(change.target.value)}
        />
        <SelectField label="Event" required options={EVENTS} value={event} onChange={(change) => setEvent(change.target.value)} />
        <SelectField label="Event Reason" placeholder="Select" options={reasons} value={eventReason} onChange={(change) => setEventReason(change.target.value)} />
        <DateField label="Start Date" required value={startDay} onChange={(change) => setStartDay(change.target.value)} error={errors.startDay} />
        <TextField label="Start Time" type="time" required value={starts} onChange={(change) => setStarts(change.target.value)} error={errors.starts} />
        <DateField label="End Date" required value={endDay} onChange={(change) => setEndDay(change.target.value)} error={errors.endDay} />
        <TextField label="End Time" type="time" required value={ends} onChange={(change) => setEnds(change.target.value)} error={errors.ends} />
        <TextField
          label="Max Booking Per Slot"
          type="number"
          min={1}
          max={100}
          value={working ? maxPerSlot : ""}
          disabled={!working}
          hint={working ? "Empty: the resource's own." : "For working hours only."}
          onChange={(change) => setMaxPerSlot(change.target.value)}
          error={errors.maxPerSlot}
        />
      </div>
      <TextArea label="Note" value={note} onChange={(change) => setNote(change.target.value)} maxLength={400} />
      <Checkbox label="Repeat" checked={repeat} onChange={(change) => setRepeat(change.target.checked)} />
      {repeat ? (
        <div className="cc-form">
          <SelectField
            label="Repeat Every"
            options={[
              { value: "1", label: "Day" },
              { value: "7", label: "Week" },
            ]}
            value={every}
            onChange={(change) => setEvery(change.target.value)}
          />
          <DateField label="Repeat Until" required min={startDay} value={until} onChange={(change) => setUntil(change.target.value)} error={errors.until} hint={`At most ${MAX_REPEATS} events.`} />
        </div>
      ) : null}
    </Dialog>
  );
}

/** The card of a holiday or time off on the calendar, with Delete Event. */
export function BlockInfoDialog({
  block,
  resources,
  canChange,
  onClose,
}: {
  block: Block;
  resources: Resource[];
  canChange: boolean;
  onClose: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [editing, setEditing] = useState(false);
  const kind = eventOf(block);
  const word = kind === "holiday" ? "Holiday" : kind === "break" ? "Break" : "Leave";
  const user = resources.find((item) => item.id === block.resource_id)?.name ?? (block.resource_id ? "" : "Everyone");
  const start = localOf(block.starts_at);
  const end = localOf(block.ends_at);

  const remove = async () => {
    setBusy(true);
    try {
      await removeBlock(tenant.id, block.id);
      toast.success("Event deleted successfully.");
      await client.invalidateQueries({ queryKey: ["classic", "calendar"] });
      onClose();
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  if (editing) return <EditEventDialog block={block} onClose={(done) => (done ? onClose() : setEditing(false))} />;

  if (asking) {
    return (
      <Dialog
        title="Confirmation"
        onClose={() => setAsking(false)}
        width={420}
        actions={
          <>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAsking(false)}>
              No
            </button>
            <button type="button" className="cc-btn cc-btn-warn" disabled={busy} onClick={() => void remove()}>
              Yes
            </button>
          </>
        }
      >
        <p style={{ margin: 0 }}>Are you sure you want to delete this event?</p>
      </Dialog>
    );
  }

  return (
    <Dialog title={word} onClose={onClose} width={520}>
      <div className="cc-cal-info-boxes">
        <div className="cc-cal-info-box">
          <div className="cc-cal-key">TIME</div>
          <div>
            {dateText(start)} {timeText(start)} - {dateText(end)} {timeText(end)}
          </div>
        </div>
        <div className="cc-cal-info-box">
          <div className="cc-cal-key">USER</div>
          <div>{user || "--"}</div>
        </div>
      </div>
      {block.reason ? (
        <dl className="cc-cal-facts">
          <dt>Note:</dt>
          <dd>{block.reason}</dd>
        </dl>
      ) : null}
      {canChange ? (
        <div className="cc-cal-actions">
          {kind !== "holiday" ? (
            <button type="button" className="cc-btn" onClick={() => setEditing(true)}>
              Edit Event
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-warn" onClick={() => setAsking(true)}>
            Delete Event
          </button>
        </div>
      ) : null}
    </Dialog>
  );
}

/** Edit Event: time off (a break or leave) at other times, or with another reason or note. */
export function EditEventDialog({ block, onClose }: { block: Block; onClose: (done: boolean) => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const reasons = useListOptions("scheduling", "event_reason");
  const start = localOf(block.starts_at);
  const end = localOf(block.ends_at);
  const [event, setEvent] = useState<string>(eventOf(block) === "break" ? "break" : "leave");
  const [eventReason, setEventReason] = useState("");
  const [startDay, setStartDay] = useState(start.slice(0, 10));
  const [starts, setStarts] = useState(start.slice(11, 16));
  const [endDay, setEndDay] = useState(end.slice(0, 10));
  const [ends, setEnds] = useState(end.slice(11, 16));
  const [note, setNote] = useState(block.reason.replace(/^(break|leave)\b:?\s*/i, ""));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const reasonLabel = reasons.find((item) => item.value === eventReason)?.label ?? "";

  const save = async () => {
    const next: Record<string, string> = {};
    if (!startDay) next.startDay = "Start Date is required.";
    if (!starts) next.starts = "Start Time is required.";
    if (!endDay) next.endDay = "End Date is required.";
    if (!ends) next.ends = "End Time is required.";
    if (startDay && endDay && starts && ends && `${endDay}T${ends}` <= `${startDay}T${starts}`) next.ends = "End must be after the start.";
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    try {
      const label = EVENTS.find((item) => item.value === event)!.label;
      await changeBlock(tenant.id, block.id, {
        starts_at: zonedToIso(`${startDay}T${starts}`),
        ends_at: zonedToIso(`${endDay}T${ends}`),
        reason: withReason(label, withReason(reasonLabel, note)),
      });
      toast.success("Event saved successfully.");
      await client.invalidateQueries({ queryKey: ["classic", "calendar"] });
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Edit Event"
      onClose={() => onClose(false)}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onClose(false)}>
            Close
          </button>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <div className="cc-form">
        <SelectField label="Event" required options={EVENTS.filter((item) => item.value !== "working")} value={event} onChange={(change) => setEvent(change.target.value)} />
        <SelectField label="Event Reason" placeholder="Select" options={reasons} value={eventReason} onChange={(change) => setEventReason(change.target.value)} />
        <DateField label="Start Date" required value={startDay} onChange={(change) => setStartDay(change.target.value)} error={errors.startDay} />
        <TextField label="Start Time" type="time" required value={starts} onChange={(change) => setStarts(change.target.value)} error={errors.starts} />
        <DateField label="End Date" required value={endDay} onChange={(change) => setEndDay(change.target.value)} error={errors.endDay} />
        <TextField label="End Time" type="time" required value={ends} onChange={(change) => setEnds(change.target.value)} error={errors.ends} />
      </div>
      <TextArea label="Note" value={note} onChange={(change) => setNote(change.target.value)} maxLength={400} />
    </Dialog>
  );
}
