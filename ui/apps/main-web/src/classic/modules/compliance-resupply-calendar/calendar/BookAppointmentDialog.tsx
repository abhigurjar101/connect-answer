import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContacts, nameOf } from "../../../../features/contacts/api";
import { addOrder, fetchOrders } from "../../../../features/orders/api";
import { addNote } from "../../../../features/workqueue/api";
import { bookAppointment, fetchSlots, type Slot } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { Dialog } from "../../../components/Dialog";
import { DateField, SelectField, TextArea, TextField } from "../../../components/Fields";
import { useClassicAccess } from "../../../shell/access";
import { useClassicToast } from "../../../components/Toasts";
import { dateText, dayLabel, localOf, MultiSelect, NoData, shiftDay, sundayOf, timeText, todayIso, useBranchList, useListOptions, useResources, useTypes } from "./shared";

/**
 * "Book Appointment" (the old test-book-appointment dialog): step one, Appointment
 * Information (date, type, patient, and an existing order or a new one with its type and
 * note); step two, Select Slot (a week strip, the facility's time zone, the resources, the
 * free slots by resource) and the booking card. A new order is added when the slot is
 * booked, and the appointment is booked on it.
 */
export function BookAppointmentDialog({ onClose }: { onClose: (done: boolean) => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const types = useTypes().filter((item) => item.active);
  const resources = useResources();
  const branches = useBranchList();
  const access = useClassicAccess();
  const canAddOrder = access.canWrite("orders.change");
  const orderTypes = useListOptions("orders", "order_type");

  const [step, setStep] = useState(0);
  const [day, setDay] = useState(todayIso());
  const [typeId, setTypeId] = useState("");
  const [search, setSearch] = useState("");
  const [patientId, setPatientId] = useState("");
  const [orderMode, setOrderMode] = useState<"EXISTING" | "NEW">("EXISTING");
  const [orderId, setOrderId] = useState("");
  const [newType, setNewType] = useState("");
  const [newNote, setNewNote] = useState("");
  const [chosenResources, setChosenResources] = useState<string[]>([]);
  const [searched, setSearched] = useState<{ day: string; resources: string[] } | null>(null);
  const [expanded, setExpanded] = useState(0);
  const [slot, setSlot] = useState<Slot | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const patients = useQuery({
    queryKey: ["classic", "calendar", "patients", tenant.id, search.trim()],
    enabled: search.trim().length >= 2,
    retry: false,
    queryFn: () => fetchContacts(tenant.id, { q: search.trim(), limit: 25 }).then((page) => page.rows),
  });
  const orders = useQuery({
    queryKey: ["classic", "calendar", "patient-orders", tenant.id, patientId],
    enabled: Boolean(patientId),
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: patientId, limit: 50 }).then((page) => page.rows),
  });
  const type = types.find((item) => item.id === typeId);
  const fitting = resources.filter((item) => item.active && (!type || type.resource_kinds.length === 0 || type.resource_kinds.includes(item.kind)));
  const slots = useQuery({
    queryKey: ["classic", "calendar", "slots", tenant.id, typeId, searched],
    enabled: Boolean(searched && typeId),
    retry: false,
    queryFn: () => fetchSlots(tenant.id, { type_id: typeId, first_day: searched!.day, last_day: searched!.day, limit: 200 }).then((page) => page.rows),
  });

  const patientName = (() => {
    const found = patients.data?.find((item) => item.id === patientId);
    return found ? nameOf(found) : "";
  })();
  const order = orders.data?.find((item) => item.id === orderId);
  const resourceName = (id: string) => resources.find((item) => item.id === id)?.name ?? "Resource";
  const branchName = (id: string | null) => branches.find((item) => item.id === id)?.name ?? "";

  const next = () => {
    const found: Record<string, string> = {};
    if (!day) found.day = "Appointment Date is required.";
    else if (day < todayIso()) found.day = "Appointment Date cannot be before the Current Date.";
    if (!typeId) found.type = "Appointment Type is required.";
    if (!patientId) found.patient = "Patient is required.";
    if (orderMode === "NEW" && !newType) found.orderType = "Order Type is required.";
    setErrors(found);
    if (Object.keys(found).length) return;
    setStep(1);
  };

  const runSearch = () => {
    if (chosenResources.length === 0) {
      setErrors({ resources: "Resource is required." });
      return;
    }
    setErrors({});
    setSlot(null);
    setExpanded(0);
    setSearched({ day, resources: chosenResources });
  };

  const book = async () => {
    if (!slot || !type) return;
    setBusy(true);
    try {
      let target = orderMode === "EXISTING" ? order : undefined;
      if (orderMode === "NEW") {
        const branchId = resources.find((item) => item.id === slot.resource_id)?.branch_id ?? null;
        target = await addOrder(tenant.id, { contact_id: patientId, order_type: newType, branch_id: branchId });
        if (newNote.trim()) await addNote(tenant.id, { record_type: "order", record_id: target.id, text: newNote.trim() });
      }
      await bookAppointment(tenant.id, {
        record_type: target ? "order" : "contact",
        record_id: target ? target.id : patientId,
        type_id: type.id,
        starts_at: slot.starts_at,
        resource_id: slot.resource_id,
        branch_id: target?.branch_id ?? null,
        order_id: target?.id ?? null,
        contact_id: patientId,
      });
      toast.success("Appointment booked successfully.");
      await client.invalidateQueries({ queryKey: ["classic", "calendar"] });
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  const byResource = new Map<string, Slot[]>();
  for (const item of slots.data ?? []) {
    if (searched && !searched.resources.includes(item.resource_id)) continue;
    const list = byResource.get(item.resource_id) ?? [];
    list.push(item);
    byResource.set(item.resource_id, list);
  }
  const week = Array.from({ length: 7 }, (_, index) => shiftDay(sundayOf(day), index));
  /** The facility's time zone: the chosen resource's branch, else the order's, else this browser's. */
  const facilityZone = (() => {
    const resourceBranch = resources.find((item) => item.id === (slot?.resource_id ?? chosenResources[0]))?.branch_id ?? null;
    const zoneOf = (id: string | null | undefined) => branches.find((item) => item.id === id)?.time_zone ?? "";
    return zoneOf(resourceBranch) || zoneOf(order?.branch_id) || Intl.DateTimeFormat().resolvedOptions().timeZone;
  })();
  const newTypeLabel = orderTypes.find((item) => item.value === newType)?.label ?? newType;

  return (
    <Dialog
      title="Book Appointment"
      onClose={() => onClose(false)}
      width={980}
      actions={
        <>
          {step ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setStep(0)}>
              Back
            </button>
          ) : (
            <button type="button" className="cc-btn" onClick={next}>
              Next
            </button>
          )}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onClose(false)}>
            Close
          </button>
        </>
      }
    >
      <div className="cc-steps" aria-label="Steps">
        <span aria-current={step === 0 ? "step" : undefined}>1. Appointment Information</span>
        <span aria-current={step === 1 ? "step" : undefined}>2. Select Slot</span>
      </div>
      {step === 0 ? (
        <>
          <div className="cc-form">
            <DateField label="Appointment Date" required min={todayIso()} value={day} onChange={(event) => setDay(event.target.value)} error={errors.day} />
            <SelectField
              label="Appointment Type"
              required
              placeholder="Select"
              options={types.map((item) => ({ value: item.id, label: item.name }))}
              value={typeId}
              onChange={(event) => setTypeId(event.target.value)}
              error={errors.type}
            />
            <TextField label="Search Patient" placeholder="Name, phone or number" value={search} onChange={(event) => setSearch(event.target.value)} />
            <SelectField
              label="Patient"
              required
              placeholder={search.trim().length < 2 ? "Search first" : "Select"}
              options={(patients.data ?? []).map((item) => ({ value: item.id, label: nameOf(item) }))}
              value={patientId}
              onChange={(event) => {
                setPatientId(event.target.value);
                setOrderId("");
              }}
              error={errors.patient}
            />
          </div>
          <fieldset className="cc-orderbox">
            <legend>Order</legend>
            <div className="cc-radio-row" role="radiogroup" aria-label="Order">
              <label className="cc-check">
                <input type="radio" name="orderMode" checked={orderMode === "EXISTING"} onChange={() => setOrderMode("EXISTING")} />
                <span>Select Existing Order</span>
              </label>
              <label className="cc-check">
                <input type="radio" name="orderMode" disabled={!canAddOrder} checked={orderMode === "NEW"} onChange={() => setOrderMode("NEW")} />
                <span>Create New Order</span>
              </label>
            </div>
            {orderMode === "EXISTING" ? (
              !patientId ? (
                <p className="cc-route-muted">Choose a patient to see their orders.</p>
              ) : orders.isPending ? (
                <p className="cc-loading">Loading...</p>
              ) : (orders.data ?? []).length === 0 ? (
                <p className="cc-route-muted">This patient has no orders. The appointment is booked on the patient.</p>
              ) : (
                <div role="radiogroup" aria-label="Existing orders">
                  {(orders.data ?? []).map((item) => (
                    <label key={item.id} className="cc-order-item" data-selected={orderId === item.id}>
                      <input type="radio" name="orderId" checked={orderId === item.id} onChange={() => setOrderId(item.id)} />
                      <span>
                        <b>
                          {item.number} - {item.order_type.replace(/_/g, " ")}
                        </b>
                        <span className="cc-route-muted">
                          Branch Office: {branchName(item.branch_id) || "--"} | Order Date: {dateText(item.created_at)}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              )
            ) : (
              <div className="cc-form">
                <SelectField label="Order Type" required placeholder="Select" options={orderTypes} value={newType} onChange={(event) => setNewType(event.target.value)} error={errors.orderType} />
                <TextArea label="Note" value={newNote} onChange={(event) => setNewNote(event.target.value)} maxLength={4000} />
              </div>
            )}
          </fieldset>
        </>
      ) : (
        <div>
          <div className="cc-weekstrip" role="group" aria-label="Week">
            {week.map((item) => (
              <button key={item} type="button" aria-pressed={item === day} disabled={item < todayIso()} onClick={() => setDay(item)}>
                {dayLabel(item)}
              </button>
            ))}
          </div>
          <div className="cc-cal-filter" style={{ padding: 0 }}>
            <TextField label="Facility Timezone" value={facilityZone} disabled />
            <MultiSelect
              label="Resource"
              required
              options={fitting.map((item) => ({ value: item.id, label: item.name }))}
              value={chosenResources}
              onChange={setChosenResources}
              error={errors.resources}
            />
            <div className="cc-cal-filter-actions" style={{ justifyContent: "flex-start" }}>
              <button type="button" className="cc-btn" onClick={runSearch}>
                Search
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onClose(false)}>
                Cancel
              </button>
            </div>
          </div>
          <strong style={{ color: "var(--cc-blue)" }}>Select Your Preferred Slot</strong>
          {!searched ? (
            <NoData text="Choose the resources and search to see the free slots." />
          ) : slots.isPending ? (
            <p className="cc-loading" role="status">
              Loading...
            </p>
          ) : slots.error ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {messageOf(slots.error)}
            </div>
          ) : byResource.size === 0 ? (
            <NoData />
          ) : (
            [...byResource.entries()].map(([resourceId, list], index) => (
              <div key={resourceId} className="cc-slot-res">
                <button type="button" className="cc-slot-head" aria-expanded={expanded === index} onClick={() => setExpanded(expanded === index ? -1 : index)}>
                  <span>{resourceName(resourceId)}</span>
                  {expanded === index ? <ChevronUp size={20} aria-hidden /> : <ChevronDown size={20} aria-hidden />}
                </button>
                {expanded === index ? (
                  <>
                    <div className="cc-route-muted">{type?.name}</div>
                    <div className="cc-slots">
                      {list.map((item) => (
                        <button
                          key={item.starts_at}
                          type="button"
                          className="cc-slot"
                          aria-pressed={slot?.starts_at === item.starts_at && slot.resource_id === item.resource_id}
                          onClick={() => setSlot(item)}
                        >
                          {timeText(localOf(item.starts_at))}
                        </button>
                      ))}
                    </div>
                  </>
                ) : null}
              </div>
            ))
          )}
          {slot ? (
            <section className="cc-book-panel" aria-label="Book Appointment">
              <h3>Book Appointment</h3>
              <dl className="cc-cal-facts">
                <dt>Patient</dt>
                <dd>{patientName || "Patient"}</dd>
                <dt>Order#</dt>
                <dd>{orderMode === "NEW" ? `New order - ${newTypeLabel}` : order ? `${order.number} - ${order.order_type.replace(/_/g, " ")}` : "--"}</dd>
                <dt>Resource</dt>
                <dd>{resourceName(slot.resource_id)}</dd>
                <dt>Appointment Duration</dt>
                <dd>{type ? `${type.minutes} minutes` : "--"}</dd>
                <dt>Appointment Date/Time</dt>
                <dd>
                  {dateText(localOf(slot.starts_at))} {timeText(localOf(slot.starts_at))} - {timeText(localOf(slot.ends_at))}
                </dd>
                <dt>Appointment Type</dt>
                <dd>{type?.name}</dd>
              </dl>
              <div className="cc-cal-actions">
                <button type="button" className="cc-btn" disabled={busy} onClick={() => void book()}>
                  Book
                </button>
                <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setSlot(null)}>
                  Cancel
                </button>
              </div>
            </section>
          ) : null}
        </div>
      )}
    </Dialog>
  );
}
