import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlusCircle } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import { saveProfile, type Contact } from "../../../../../features/contacts/api";
import { DEVICE_STATUS, fetchDevices, fetchTherapy, fetchUsage, fetchWindows, minutesText, monitor, type Device, type TherapyDay } from "../../../../../features/compliance/api";
import { fetchInsurance, fetchOrders, type OrderInsurance } from "../../../../../features/orders/api";
import { messageOf } from "../../../../../lib/api";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, StatusChip, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../../../components";
import { mdy, todayIso } from "../../shared/format";
import { orderPath } from "../common";
import { profileInput, useContactLists, useMakers, useProfile } from "../extras";

/**
 * The old Compliance tab: the patient's monitored devices, each opening the registered
 * compliance view (device information, payor, usage, therapy) with its 30-day usage
 * summary. The payor is the order's primary insurance; the therapy block is the latest day
 * the maker's system sent (pressure, AHI and the device's own settings, such as EPR and the
 * events per hour). Adding compliance keeps the manufacturer on the device and the
 * compliance type in the patient's details.
 */

/** The order's primary payer as the old Payor box shows it. */
export function payorOf(insurance: OrderInsurance | undefined): string {
  if (!insurance) return "--";
  if (insurance.self_pay) return "Self Pay";
  const primary = [...insurance.policies].sort((a, b) => a.rank - b.rank)[0];
  if (!primary) return "--";
  return [primary.payer_name || primary.payer_id, primary.plan_name].filter(Boolean).join(" - ");
}

const cm = (value: number | null | undefined) => (value === null || value === undefined ? "--" : `${value} cmH2O`);

/** The therapy block's lines from the most recent day received. */
export function therapyFacts(days: TherapyDay[]): { label: string; value: string }[] {
  const latest = [...days].sort((a, b) => b.day.localeCompare(a.day))[0];
  if (!latest) return [];
  const facts = [
    { label: "Day", value: mdy(latest.day) },
    { label: "AHI", value: latest.ahi === null || latest.ahi === undefined ? "--" : String(latest.ahi) },
    { label: "Pressure (median)", value: cm(latest.pressure_median) },
    { label: "Pressure (95%)", value: cm(latest.pressure_95) },
    { label: "Pressure (max)", value: cm(latest.pressure_max) },
    { label: "Leak (median)", value: latest.leak_median === null || latest.leak_median === undefined ? "--" : `${latest.leak_median} L/min` },
  ];
  for (const [name, value] of Object.entries(latest.settings ?? {})) facts.push({ label: name.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase()), value });
  return facts;
}

/** The old usage block's numbers from the daily minutes. */
export function usageSummary(rows: { minutes: number }[], totalDays: number) {
  const used = rows.filter((row) => row.minutes > 0);
  const fourHours = rows.filter((row) => row.minutes >= 240).length;
  const total = rows.reduce((sum, row) => sum + row.minutes, 0);
  const sorted = used.map((row) => row.minutes).sort((a, b) => a - b);
  const median = sorted.length ? sorted[Math.floor(sorted.length / 2)]! : 0;
  return {
    usageDays: `${used.length}/${totalDays}`,
    fourHours,
    fourHoursPercent: totalDays ? Math.round((fourHours / totalDays) * 100) : 0,
    averageUsed: used.length ? Math.round(total / used.length) : 0,
    averageAll: totalDays ? Math.round(total / totalDays) : 0,
    median,
  };
}

function minusDays(day: string, days: number) {
  const date = new Date(`${day}T00:00:00`);
  date.setDate(date.getDate() - days);
  return date.toISOString().slice(0, 10);
}

function DeviceView({ device }: { device: Device }) {
  const { tenant } = useWorkspace();
  const end = todayIso();
  const start = minusDays(end, 29);
  const usage = useQuery({ queryKey: ["classic", "po", "usage", tenant.id, device.id, start], retry: false, queryFn: () => fetchUsage(tenant.id, device.id, start, end) });
  const windows = useQuery({ queryKey: ["classic", "po", "windows", tenant.id, device.id], retry: false, queryFn: () => fetchWindows(tenant.id, device.id, 10) });
  const insurance = useQuery({ queryKey: ["classic", "po", "order-insurance", tenant.id, device.order_id], retry: false, queryFn: () => fetchInsurance(tenant.id, device.order_id) });
  const therapy = useQuery({ queryKey: ["classic", "po", "therapy", tenant.id, device.id, start], retry: false, queryFn: () => fetchTherapy(tenant.id, device.id, start, end) });
  const summary = usageSummary(usage.data ?? [], 30);
  const facts = therapyFacts(therapy.data ?? []);
  return (
    <section className="pt-section" aria-label="Compliance">
      <div className="pt-section-head">Compliance</div>
      <div className="pt-totals">
        <div>
          DEVICE INFORMATION
          <b>{device.item_code}</b>
          Serial Number: {device.has_serial ? "On file" : "--"}
        </div>
        <div>
          Payor
          <b>{insurance.isError ? "--" : payorOf(insurance.data)}</b>
        </div>
        <div>
          Compliance
          <b>{DEVICE_STATUS[device.status] ?? device.status}</b>
          {device.met_on ? `Met on ${mdy(device.met_on)}` : ""}
        </div>
      </div>
      <div className="po-section-title">USAGE</div>
      <LoadState loading={usage.isPending} error={usage.error}>
        <dl className="po-facts">
          <div>
            <dt>Usage Days</dt>
            <dd>{summary.usageDays}</dd>
          </div>
          <div>
            <dt>&gt;= 4 Hours</dt>
            <dd>
              {summary.fourHours} ({summary.fourHoursPercent}%)
            </dd>
          </div>
          <div>
            <dt>Average Usage (total days)</dt>
            <dd>{minutesText(summary.averageAll)}</dd>
          </div>
          <div>
            <dt> Average Usage (days used)</dt>
            <dd>{minutesText(summary.averageUsed)}</dd>
          </div>
          <div>
            <dt> Median Usage (days used)</dt>
            <dd>{minutesText(summary.median)}</dd>
          </div>
        </dl>
      </LoadState>
      <div className="po-section-title">THERAPY</div>
      <LoadState loading={therapy.isPending} error={therapy.error}>
        {facts.length ? (
          <dl className="po-facts">
            {facts.map((fact) => (
              <div key={fact.label}>
                <dt>{fact.label}</dt>
                <dd>{fact.value}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="pt-muted">No therapy detail received for the last 30 days.</p>
        )}
      </LoadState>
      <div className="po-section-title">Evaluations</div>
      <LoadState loading={windows.isPending} error={windows.error}>
        <table className="pt-table">
          <thead>
            <tr>
              <th>Window</th>
              <th>Result</th>
              <th>Days Met</th>
            </tr>
          </thead>
          <tbody>
            {(windows.data ?? []).map((window) => (
              <tr key={window.id}>
                <td>
                  {mdy(window.window_start)} - {mdy(window.window_end)}
                </td>
                <td>{window.result}</td>
                <td>
                  {window.days_met}/{window.days_required}
                </td>
              </tr>
            ))}
            {windows.data?.length === 0 ? (
              <tr>
                <td colSpan={3}>No records found.</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </LoadState>
    </section>
  );
}

function MonitorDialog({ contact, onClose, onSaved }: { contact: Contact; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [orderId, setOrderId] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState("");
  const [reference, setReference] = useState("");
  const [maker, setMaker] = useState("");
  const [kind, setKind] = useState("");
  const makers = useMakers();
  const contactLists = useContactLists();
  const profile = useProfile(contact.id);
  const access = useClassicAccess();
  const canProfile = !profile.isError && access.canWrite("contacts.patient_profile.change");
  const orders = useQuery({ queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "compliance"], retry: false, queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 100 }) });
  const order = orders.data?.rows.find((item) => item.id === orderId);
  const save = useMutation({
    mutationFn: async () => {
      const device = await monitor(tenant.id, { contact_id: contact.id, order_id: orderId, item_code: code, setup_on: setup || null, patient_reference: reference, maker });
      if (canProfile && (kind || maker || setup)) {
        const input = profileInput(profile.data);
        const extra = { ...input.extra!, compliance_type: kind || input.extra!.compliance_type, compliance_maker: maker || input.extra!.compliance_maker, compliance_setup_on: setup || input.extra!.compliance_setup_on };
        await saveProfile(tenant.id, contact.id, { ...input, extra });
      }
      return device;
    },
    onSuccess: () => {
      toast.success("Compliance saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Add Compliance"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!orderId || !code || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Order" required placeholder="Select" options={(orders.data?.rows ?? []).map((item) => ({ value: item.id, label: item.number }))} value={orderId} onChange={(event) => setOrderId(event.target.value)} />
        <SelectField label="Product" required placeholder="Select" options={(order?.items ?? []).map((item) => ({ value: item.code, label: item.code }))} value={code} onChange={(event) => setCode(event.target.value)} />
        <DateField label="Compliance Setup Date" value={setup} onChange={(event) => setSetup(event.target.value)} />
        <TextField label="Manufacturer Patient ID" value={reference} onChange={(event) => setReference(event.target.value)} />
        <SelectField label="Manufacturer" placeholder="Select" options={makers} value={maker} onChange={(event) => setMaker(event.target.value)} />
        <SelectField label="Compliance Type" placeholder="Select" disabled={!canProfile} options={contactLists.optionsOf("compliance_type")} value={kind} onChange={(event) => setKind(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

export function ComplianceTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const [open, setOpen] = useState<Device | null>(null);
  const [adding, setAdding] = useState(false);
  const devices = useQuery({
    queryKey: ["classic", "po", "devices", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchDevices(tenant.id, { contact_id: contact.id, limit: 100 }),
  });
  const columns: GridColumn<Device>[] = [
    { id: "item_code", header: "HCPCS" },
    { id: "setup_on", header: "Setup Date", value: (row) => row.setup_on, cell: (row) => mdy(row.setup_on) },
    { id: "status", header: "Status", value: (row) => DEVICE_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={DEVICE_STATUS[row.status] ?? row.status} /> },
    { id: "met_on", header: "Compliant On", value: (row) => row.met_on ?? "", cell: (row) => mdy(row.met_on) },
    { id: "connected", header: "Connected", value: (row) => (row.connected ? "Yes" : "No") },
    { id: "fetched_through", header: "Data Through", value: (row) => row.fetched_through ?? "", cell: (row) => mdy(row.fetched_through) },
    { id: "order_id", header: "Order #", value: (row) => row.order_id, cell: (row) => <Link to={orderPath(row.order_id)}>Open</Link> },
  ];
  return (
    <div>
      <section className="po-panel" aria-label="Compliance Devices">
        <div className="po-panel-head" style={{ display: "flex" }}>
          <span>Compliance ({devices.data?.total ?? 0})</span>
          <span style={{ flex: 1 }} />
          {access.canWrite("compliance.change") && contact.active ? (
            <button type="button" className="cc-icon-button" aria-label="Add Compliance" title="Add Compliance" onClick={() => setAdding(true)}>
              <PlusCircle size={20} aria-hidden />
            </button>
          ) : null}
        </div>
        <div className="po-panel-body">
          <LoadState loading={devices.isPending} error={devices.error} onRetry={() => void devices.refetch()}>
            <DataGrid label="Compliance" columns={columns} rows={devices.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} onRowClick={setOpen} />
          </LoadState>
        </div>
      </section>
      {open ? <DeviceView key={open.id} device={open} /> : null}
      {adding ? <MonitorDialog contact={contact} onClose={() => setAdding(false)} onSaved={() => void client.invalidateQueries({ queryKey: ["classic", "po", "devices"] })} /> : null}
    </div>
  );
}
