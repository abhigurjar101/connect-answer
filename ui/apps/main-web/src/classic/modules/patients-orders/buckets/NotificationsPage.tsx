import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck, CircleCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { closeItem, fetchItems, ITEM_ACTION, markSeen, respondItem, type ItemAction, type WorkItem } from "../../../../features/workqueue/api";
import { messageOf } from "../../../../lib/api";
import { DateField, LoadState, SelectField, Tabs, TextField, useClassicAccess, useClassicToast } from "../../../components";
import { firstLast, mdyTime, words } from "../shared/format";
import { useContacts, usePeople } from "../shared/lookups";
import { orderPath, patientPath, useOrdersById } from "./orderGrid";
import "./buckets.css";

/**
 * The old Notification Dashboard: "Patient Notifications" and "System Notifications"
 * tabs, each with a filter panel on the left (the notification types with their unread
 * counts, then Assign To, a date range, Patient and Mobile (the patient a notification is
 * about, directly or through its order), Search and Clear) and the
 * notifications on the right, each with its type, patient, order, sender and age, and
 * "Mark as Read". The notifications are the work queue's "Needs you" items: those about a
 * patient or an order are patient notifications, the rest are system notifications.
 */

const PATIENT_RECORDS = new Set(["contact", "order"]);

function age(iso: string): string {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60_000));
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

interface Filters {
  kinds: string[];
  view: "mine" | "all";
  from: string;
  to: string;
  text: string;
  patient: string;
  mobile: string;
}

const NO_FILTERS: Filters = { kinds: [], view: "mine", from: "", to: "", text: "", patient: "", mobile: "" };

const digits = (value: string | null | undefined) => (value ?? "").replace(/\D/g, "");

function NotificationCard({ item, onChanged }: { item: WorkItem; onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const people = usePeople();
  const access = useClassicAccess();
  const [answer, setAnswer] = useState("");
  const act = useMutation({
    mutationFn: (what: "seen" | "close" | ItemAction) =>
      what === "seen" ? markSeen(tenant.id, item.id) : what === "close" ? closeItem(tenant.id, item.id, "Closed from notifications") : respondItem(tenant.id, item.id, what, answer),
    onSuccess: (_found, what) => {
      toast.success(what === "seen" ? "Marked as read." : "Saved successfully.");
      onChanged();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const canChange = access.canWrite("workqueue.change");
  const link =
    item.record_type === "order" ? orderPath(item.record_id) : item.record_type === "contact" ? patientPath(item.record_id) : null;
  return (
    <article className="pb-note-card" data-seen={item.seen} data-severity={item.severity} aria-label={`Notification ${item.summary}`}>
      <div className="pb-note-line">
        <Bell size={14} aria-hidden />
        <span>
          Type: <b>{words(item.kind)}</b>
        </span>
        {link ? (
          <span>
            {item.record_type === "order" ? "Order #:" : "Patient:"} <Link to={link}>Open</Link>
          </span>
        ) : null}
        <span>
          From: <b>{item.raised_by_module ? words(item.raised_by_module) : people.nameOf(item.raised_by) || "System"}</b>
        </span>
        {item.assigned_to ? (
          <span>
            Assign To: <b>{people.nameOf(item.assigned_to)}</b>
          </span>
        ) : null}
        <span className="pb-time" title={mdyTime(item.opened_at)}>
          {age(item.opened_at)}
        </span>
      </div>
      <p style={{ margin: "6px 0" }}>
        <b>Subject:</b> {item.summary}
      </p>
      {item.state !== "open" ? (
        <p className="cc-field-hint">
          Closed {mdyTime(item.closed_at)} {item.resolution}
        </p>
      ) : canChange ? (
        <div className="po-toolbar">
          {item.actions.includes("answer") ? (
            <TextField label="Answer" value={answer} onChange={(event) => setAnswer(event.target.value)} />
          ) : null}
          {(item.actions as ItemAction[]).map((action) => (
            <button key={action} type="button" className="cc-btn po-small" disabled={act.isPending || (action === "answer" && !answer.trim())} onClick={() => act.mutate(action)}>
              {ITEM_ACTION[action] ?? words(action)}
            </button>
          ))}
          {!item.seen ? (
            <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={act.isPending} onClick={() => act.mutate("seen")}>
              <CheckCheck size={14} aria-hidden /> Mark as Read
            </button>
          ) : (
            <span className="cc-field-hint">
              <CircleCheck size={14} aria-hidden /> Read
            </span>
          )}
          {item.settles_here ? null : (
            <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={act.isPending} onClick={() => act.mutate("close")}>
              Close
            </button>
          )}
        </div>
      ) : null}
    </article>
  );
}

function NotificationList({ patient }: { patient: boolean }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const [draft, setDraft] = useState<Filters>(NO_FILTERS);
  const [applied, setApplied] = useState<Filters>(NO_FILTERS);
  const items = useQuery({
    queryKey: ["classic", "po", "notifications", tenant.id, applied.view],
    retry: false,
    queryFn: () => fetchItems(tenant.id, { view: applied.view, limit: 200 }),
  });
  const mine = useMemo(() => (items.data?.rows ?? []).filter((item) => PATIENT_RECORDS.has(item.record_type) === patient), [items.data, patient]);
  const kinds = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of mine) counts.set(item.kind, (counts.get(item.kind) ?? 0) + (item.seen ? 0 : 1));
    return [...counts.entries()];
  }, [mine]);
  const byPatient = Boolean(applied.patient.trim() || digits(applied.mobile));
  const orders = useOrdersById(byPatient ? mine.filter((item) => item.record_type === "order").map((item) => item.record_id) : []);
  const contactOf = (item: WorkItem) => (item.record_type === "contact" ? item.record_id : (orders.get(item.record_id)?.contact_id ?? ""));
  const contacts = useContacts(byPatient ? mine.map(contactOf) : []);
  const shown = mine.filter((item) => {
    if (applied.kinds.length && !applied.kinds.includes(item.kind)) return false;
    const day = item.opened_at.slice(0, 10);
    if (applied.from && day < applied.from) return false;
    if (applied.to && day > applied.to) return false;
    if (applied.text && !item.summary.toLowerCase().includes(applied.text.toLowerCase())) return false;
    if (byPatient) {
      const contact = contacts.get(contactOf(item));
      if (!contact) return false;
      const name = applied.patient.trim().toLowerCase();
      if (name && !`${firstLast(contact)} ${contact.last_name}, ${contact.first_name}`.toLowerCase().includes(name)) return false;
      const mobile = digits(applied.mobile);
      if (mobile && !digits(contact.mobile).includes(mobile) && !digits(contact.phone).includes(mobile)) return false;
    }
    return true;
  });
  const toggleKind = (kind: string) =>
    setDraft((now) => ({ ...now, kinds: now.kinds.includes(kind) ? now.kinds.filter((k) => k !== kind) : [...now.kinds, kind] }));
  return (
    <div className="pb-notify">
      <aside className="pb-filter" aria-label="Filter">
        <div className="pb-filter-head">Filter</div>
        <div className="pb-filter-title">Type</div>
        <div className="pb-filter-body">
          {kinds.length === 0 ? <p className="cc-field-hint">No types yet.</p> : null}
          {kinds.map(([kind, unread]) => (
            <button
              key={kind}
              type="button"
              className="pb-type"
              aria-pressed={draft.kinds.includes(kind)}
              title={draft.kinds.includes(kind) ? "Click to Unselect" : "Click to Select"}
              onClick={() => toggleKind(kind)}
            >
              <span style={{ flex: 1 }}>{words(kind)}</span>
              {unread > 0 ? <span className="pb-unread">({unread})</span> : null}
              {draft.kinds.includes(kind) ? <CheckCheck size={14} aria-hidden /> : null}
            </button>
          ))}
        </div>
        <div className="pb-filter-title">Other</div>
        <div className="pb-filter-body">
          <SelectField
            label="Assign To"
            options={[
              { value: "mine", label: "Me" },
              { value: "all", label: "Everyone" },
            ]}
            value={draft.view}
            onChange={(event) => setDraft({ ...draft, view: event.target.value as Filters["view"] })}
          />
          <DateField label="From Date" value={draft.from} onChange={(event) => setDraft({ ...draft, from: event.target.value })} />
          <DateField label="To Date" value={draft.to} onChange={(event) => setDraft({ ...draft, to: event.target.value })} />
          {patient ? (
            <>
              <TextField label="Patient" value={draft.patient} onChange={(event) => setDraft({ ...draft, patient: event.target.value })} />
              <TextField label="Mobile" inputMode="tel" value={draft.mobile} onChange={(event) => setDraft({ ...draft, mobile: event.target.value })} />
            </>
          ) : null}
          <TextField label="Subject" value={draft.text} onChange={(event) => setDraft({ ...draft, text: event.target.value })} />
        </div>
        <div className="pb-filter-foot">
          <button type="button" className="cc-btn" onClick={() => setApplied(draft)}>
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setDraft(NO_FILTERS);
              setApplied(NO_FILTERS);
            }}
          >
            Clear
          </button>
        </div>
      </aside>
      <section aria-label="Notifications">
        <LoadState loading={items.isPending} error={items.error} onRetry={() => void items.refetch()}>
          {shown.length === 0 ? (
            <div className="pb-empty">
              <Bell size={64} strokeWidth={1} aria-hidden />
              <p>No notifications found.</p>
            </div>
          ) : (
            shown.map((item) => (
              <NotificationCard key={item.id} item={item} onChanged={() => void client.invalidateQueries({ queryKey: ["classic", "po", "notifications"] })} />
            ))
          )}
        </LoadState>
      </section>
    </div>
  );
}

export function NotificationsPage() {
  return (
    <Tabs
      label="Notifications"
      items={[
        { id: "patient", label: "Patient Notifications", content: <NotificationList patient /> },
        { id: "system", label: "System Notifications", content: <NotificationList patient={false} /> },
      ]}
    />
  );
}
