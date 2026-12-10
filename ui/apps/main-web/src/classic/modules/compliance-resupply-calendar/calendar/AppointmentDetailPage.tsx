import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { APPOINTMENT_STATUS, fetchAppointment, fetchAppointmentHistory, moveAppointment, type AppointmentMove } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { Card, LoadState } from "../../../components/Card";
import { DataGrid, type GridColumn } from "../../../components/DataGrid";
import { useClassicToast } from "../../../components/Toasts";
import { useClassicAccess } from "../../../shell/access";
import { ActionDialog, AppointmentActions, AppointmentSummary, type AppointmentAction } from "./AppointmentDialogs";
import { CALENDAR_ROOT, CalendarTabs, dateText, localOf, timeText, useBranchList, useCalendarHeader, useOrdersById, usePatientNames, useResources, useTypes, words } from "./shared";

/**
 * One appointment, opened from the calendar's card ("Open") or a link: the card's facts,
 * the old actions (Patient No Show, Reassign User, Reschedule Appt., Cancel Appt.), the
 * moves forward (Confirm, On the way, Done) and the appointment's history.
 */
export function AppointmentDetailPage() {
  const { appointmentId = "" } = useParams();
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const client = useQueryClient();
  const canBook = access.canWrite("scheduling.change");
  const resources = useResources();
  const types = useTypes();
  const branches = useBranchList();
  const [action, setAction] = useState<AppointmentAction | null>(null);
  const [busy, setBusy] = useState(false);
  useCalendarHeader("Appointment");

  const appointment = useQuery({
    queryKey: ["classic", "calendar", "appointment", tenant.id, appointmentId],
    retry: false,
    queryFn: () => fetchAppointment(tenant.id, appointmentId),
  });
  const history = useQuery({
    queryKey: ["classic", "calendar", "appointment-history", tenant.id, appointmentId],
    retry: false,
    queryFn: () => fetchAppointmentHistory(tenant.id, appointmentId),
  });
  const patients = usePatientNames([appointment.data?.contact_id]);
  const orders = useOrdersById([appointment.data?.order_id]);
  const lookups = { resources, types, patients, orders, branchName: (id: string | null) => branches.find((item) => item.id === id)?.name ?? "" };

  const move = async (to: "confirmed" | "en_route" | "done", done: string) => {
    if (!appointment.data) return;
    setBusy(true);
    try {
      await moveAppointment(tenant.id, appointment.data.id, to, "");
      toast.success(done);
      await client.invalidateQueries({ queryKey: ["classic", "calendar"] });
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  const columns: GridColumn<AppointmentMove>[] = [
    { id: "at", header: "Date", value: (row) => row.at, cell: (row) => `${dateText(localOf(row.at))} ${timeText(localOf(row.at))}` },
    { id: "from_status", header: "From", value: (row) => (row.from_status ? (APPOINTMENT_STATUS[row.from_status] ?? words(row.from_status)) : "") },
    { id: "to_status", header: "To", value: (row) => APPOINTMENT_STATUS[row.to_status] ?? words(row.to_status) },
    { id: "origin", header: "By", value: (row) => (row.by_module ? words(row.by_module) : words(row.origin)) },
    { id: "reason", header: "Reason" },
  ];

  const status = appointment.data?.status ?? "";
  return (
    <div>
      <CalendarTabs />
      <LoadState loading={appointment.isPending} error={appointment.error} onRetry={() => void appointment.refetch()}>
        {appointment.data ? (
          <>
            <Card title="Appointment" actions={<Link to={`${CALENDAR_ROOT}/appointment`}>Back to Calendar</Link>}>
              <AppointmentSummary appointment={appointment.data} lookups={lookups} />
              {canBook ? (
                <AppointmentActions
                  appointment={appointment.data}
                  onAction={setAction}
                  extra={
                    <>
                      {status === "requested" || status === "booked" ? (
                        <button type="button" className="cc-btn" disabled={busy} onClick={() => void move("confirmed", "Appointment confirmed successfully.")}>
                          Confirm
                        </button>
                      ) : null}
                      {status === "booked" || status === "confirmed" ? (
                        <button type="button" className="cc-btn" disabled={busy} onClick={() => void move("en_route", "Appointment marked on the way.")}>
                          On the way
                        </button>
                      ) : null}
                      {status === "booked" || status === "confirmed" || status === "en_route" ? (
                        <button type="button" className="cc-btn" disabled={busy} onClick={() => void move("done", "Appointment marked done.")}>
                          Done
                        </button>
                      ) : null}
                    </>
                  }
                />
              ) : null}
            </Card>
            <div style={{ marginTop: 8 }}>
              <Card title="History">
                <DataGrid
                  label="Appointment history"
                  columns={columns}
                  rows={history.data ?? []}
                  loading={history.isPending}
                  error={history.error ? messageOf(history.error) : undefined}
                  rowKey={(row) => `${row.at}-${row.to_status}`}
                  defaultPageSize={10}
                />
              </Card>
            </div>
            {action ? <ActionDialog action={action} appointment={appointment.data} lookups={lookups} onClose={() => setAction(null)} /> : null}
          </>
        ) : null}
      </LoadState>
    </div>
  );
}
