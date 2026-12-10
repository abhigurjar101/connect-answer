import { Link } from "react-router";

import type { Device } from "../../../../features/compliance/api";
import type { Contact } from "../../../../features/contacts/api";
import type { Order } from "../../../../features/orders/api";
import { StatusChip } from "../../../components";
import { COMPLIANCE_BASE, daysOutstanding, patientName, STATUS_LABEL, todayIso } from "./data";

/** A monitored device with the patient and order it belongs to: one row of the old
 *  compliance grids and lists. */
export interface ComplianceRow {
  id: string;
  device: Device;
  contact?: Contact;
  order?: Order;
  patient: string;
  days: number;
}

export function toRows(devices: Device[], contacts: Map<string, Contact>, orders: Map<string, Order>, today = todayIso()): ComplianceRow[] {
  return devices.map((device) => {
    const contact = contacts.get(device.contact_id);
    return {
      id: device.id,
      device,
      contact,
      order: orders.get(device.order_id),
      patient: patientName(contact) || "Patient",
      days: daysOutstanding(device, today),
    };
  });
}

/** Where a device's patient compliance view opens, inside a bucket (or "all"). */
export const devicePath = (bucketId: string, deviceId: string, tab = "report") =>
  `${COMPLIANCE_BASE}/patientComplianceDashboard/${bucketId}/${deviceId}/${tab}`;

export const orderPath = (orderId: string) => `/classic/dashboard/user/orders/${orderId}`;

export function DeviceStatusChip({ status }: { status: string }) {
  const tone = status === "met" ? "success" : status === "not_met" ? "error" : status === "at_risk" ? "warning" : status === "ended" ? "neutral" : "info";
  return <StatusChip status={status} label={STATUS_LABEL[status] ?? status} tone={tone} />;
}

export function PatientLink({ row, bucketId }: { row: ComplianceRow; bucketId: string }) {
  return <Link to={devicePath(bucketId, row.id)}>{row.patient}</Link>;
}

export function OrderNumber({ row }: { row: ComplianceRow }) {
  if (!row.order) return null;
  return <Link to={orderPath(row.order.id)}>{row.order.number}</Link>;
}

