import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { endMonitoring, fetchMakerReport, markLongTerm, removeDevice, returnDevice, type Device } from "../../../../features/compliance/api";
import { pickupOrder, type Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { Dialog, TextArea, useClassicAccess, useClassicToast, useConfirm } from "../../../components";
import { fmtDate } from "./data";

/**
 * The old footer buttons of the Report and Notes tabs: Mark as Long Term (Compliant bucket
 * only), Remove From Bucket, Create Pickup Order, Deactivate PT and, on the report, Save.
 *
 * Create Pickup Order makes a pickup order of the device's items; Deactivate PT ends the
 * monitoring with the reason given ("stop downloading future updates"). Mark as Long Term
 * moves a met device to long-term tracking; Remove From Bucket takes the device out of its
 * bucket with a reason (still evaluated; Put Back In Bucket undoes it); Save on the report
 * gets the maker's report for the dates shown and files it with the patient and the order
 * (the API's own answer shows when the maker's system is not set up).
 */

const PICKUP_MSG =
  "This action will cancel all upcoming data pulls for the reports and remove patient from the tracking. This action can not reverted. Are you sure you want to create a pick up order for this patient?";
const DEACTIVATE_MSG = "Are you sure you want to deactivate this patient? If you click Yes, system will stop downloading future updates.";

export function useRefreshCompliance() {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["classic", "compliance"] });
}

function RemoveDialog({ device, onClose }: { device: Device; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!reason.trim()) return setError("Reason is a required field.");
    setBusy(true);
    try {
      await removeDevice(tenant.id, device.id, reason);
      toast.success("Patient removed from the bucket successfully.");
      await refresh();
      onClose();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Remove From Bucket"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <TextArea label="Reason" required rows={4} value={reason} maxLength={500} error={error} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

function DeactivateDialog({ device, onClose }: { device: Device; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!reason.trim()) return setError("Notes is a required field.");
    setBusy(true);
    try {
      await endMonitoring(tenant.id, device.id, reason);
      toast.success("Patient deactivated successfully.");
      await refresh();
      onClose();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Deactivate PT"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <TextArea label="Notes" required rows={4} value={reason} maxLength={400} error={error} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

export function FooterButtons({
  device,
  order,
  bucketId,
  report,
  period,
}: {
  device: Device;
  order?: Order;
  bucketId: string;
  /** The Report tab, which also had Mark as Long Term and Save. */
  report?: boolean;
  /** The Report tab's dates: Save gets the maker's report for them. */
  period?: { from: string; to: string };
}) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const [deactivating, setDeactivating] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [busy, setBusy] = useState(false);
  const live = device.status !== "ended";
  const canChange = access.canWrite("compliance.change") && live;
  const canPickup = access.canWrite("orders.change") && Boolean(order);

  const pickup = async () => {
    if (!order || !(await confirm({ message: PICKUP_MSG }))) return;
    const items = order.items.filter((item) => item.code === device.item_code);
    setBusy(true);
    try {
      const made = await pickupOrder(tenant.id, order.id, "pickup", (items.length ? items : order.items).map((item) => item.id), "Compliance pickup");
      toast.success(`Pickup order ${made.number} created successfully.`);
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const run = async (call: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await call();
      toast.success(done);
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const deactivate = async () => {
    if (await confirm({ message: DEACTIVATE_MSG })) setDeactivating(true);
  };

  return (
    <div className="ccm-footer-buttons">
      {report && canChange && device.status === "met" && !device.long_term_since && (bucketId === "CMPL" || bucketId === "ICMPL") ? (
        <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void run(() => markLongTerm(tenant.id, device.id), "Patient marked as long term successfully.")}>
          Mark as Long Term
        </button>
      ) : null}
      {canChange && !device.removed ? (
        <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => setRemoving(true)}>
          Remove From Bucket
        </button>
      ) : null}
      {canChange && device.removed ? (
        <button type="button" className="cc-btn cc-btn-accent" disabled={busy} title={device.removed_reason} onClick={() => void run(() => returnDevice(tenant.id, device.id), "Patient put back in the bucket successfully.")}>
          Put Back In Bucket
        </button>
      ) : null}
      {canPickup ? (
        <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void pickup()}>
          Create Pickup Order
        </button>
      ) : null}
      {canChange && device.status !== "met" ? (
        <button type="button" className="cc-btn cc-btn-warn" disabled={busy} onClick={() => void deactivate()}>
          Deactivate PT
        </button>
      ) : null}
      {report && canChange && period ? (
        <button
          type="button"
          className="cc-btn ccm-green"
          disabled={busy}
          title={`Get the maker's report for ${fmtDate(period.from)} - ${fmtDate(period.to)}`}
          onClick={() => void run(() => fetchMakerReport(tenant.id, device.id, period.from, period.to), "Report saved to the patient's documents.")}
        >
          Save
        </button>
      ) : null}
      {deactivating ? <DeactivateDialog device={device} onClose={() => setDeactivating(false)} /> : null}
      {removing ? <RemoveDialog device={device} onClose={() => setRemoving(false)} /> : null}
    </div>
  );
}
