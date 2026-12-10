import { useQuery } from "@tanstack/react-query";
import { BriefcaseBusiness, Filter, Package, Settings, UserCheck, UserPlus, Users } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { useClassicAccess } from "../../../components";
import { BUCKETS, COMPLIANCE_BASE, COUNTER_BUCKETS, fetchBucketDevices, type Bucket } from "./data";
import { QuickAddDialog } from "./QuickAddDialog";

/**
 * The buttons the old compliance title bar carried on every compliance page: the filter
 * (dashboard only), the Initial Compliant, Long-Term Compliant and No Issue counters, All
 * Patient, and Add Patient with its choices. Bucket pages add "Go to Bucket".
 */

const COUNTER_ICON: Record<string, ReactNode> = {
  ICMPL: <Package size={16} aria-hidden />,
  LTCMPL: <BriefcaseBusiness size={16} aria-hidden />,
  NOISSUE: <UserCheck size={16} aria-hidden />,
};

/** A title bar counter: its count, opening its patients. */
function Counter({ bucket }: { bucket: Bucket }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "compliance", "bucket", tenant.id, bucket.id, {}],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchBucketDevices(tenant.id, bucket, { limit: 1 }).then((found) => found.total),
  });
  return (
    <Link className="cc-btn ccm-counter" to={`${COMPLIANCE_BASE}/patientComplianceDashboard/${bucket.id}`} title={bucket.label}>
      {COUNTER_ICON[bucket.id]}
      {bucket.label}
      <span className="ccm-count" aria-label={`${bucket.label} count`}>
        {count.data === undefined ? (count.isError ? "!" : "…") : count.data.toLocaleString()}
      </span>
    </Link>
  );
}

export function Menu({ label, name, icon, children }: { label: string; name?: string; icon: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  return (
    <span className="ccm-menu-wrap" ref={box}>
      <button type="button" className="cc-btn" aria-haspopup="menu" aria-expanded={open} aria-label={name} title={name} onClick={() => setOpen(!open)}>
        {icon}
        {label}
      </button>
      {open ? (
        <div className="ccm-menu" role="menu" onClick={() => setOpen(false)}>
          {children}
        </div>
      ) : null}
    </span>
  );
}

export function ComplianceHeaderActions({
  onFilter,
  filterActive,
  onSettings,
  allPatient = true,
  bucketId,
}: {
  /** The dashboard's filter button. */
  onFilter?: () => void;
  filterActive?: boolean;
  /** The settings button (people who may change the compliance settings). */
  onSettings?: () => void;
  /** Hidden on the All Patient page itself. */
  allPatient?: boolean;
  /** On a bucket page: the bucket open, for "Go to Bucket". */
  bucketId?: string;
}) {
  const access = useClassicAccess();
  const navigate = useNavigate();
  const canAdd = access.canWrite("contacts.change");
  const canMonitor = canAdd && access.canWrite("compliance.change");
  const [adding, setAdding] = useState<"quick" | "report" | null>(null);
  return (
    <span className="ccm-head-actions">
      {bucketId !== undefined ? (
        <select
          className="ccm-goto"
          aria-label="Go to Bucket"
          value={bucketId}
          onChange={(event) => void navigate(`${COMPLIANCE_BASE}/patientComplianceDashboard/${event.target.value}`)}
        >
          <option value="all">All Patients</option>
          {[...BUCKETS, ...COUNTER_BUCKETS].map((bucket) => (
            <option key={bucket.id} value={bucket.id}>
              {bucket.label}
            </option>
          ))}
        </select>
      ) : null}
      {onFilter ? (
        <button type="button" className="cc-btn" onClick={onFilter} aria-pressed={filterActive}>
          <Filter size={16} aria-hidden />
          Filter
        </button>
      ) : null}
      {access.can("compliance.see") ? COUNTER_BUCKETS.map((bucket) => <Counter key={bucket.id} bucket={bucket} />) : null}
      {allPatient ? (
        <Link className="cc-btn" to={`${COMPLIANCE_BASE}/patientSearch`}>
          <Users size={16} aria-hidden />
          All Patient
        </Link>
      ) : null}
      {canAdd ? (
        <Menu label="Add Patient" icon={<UserPlus size={16} aria-hidden />}>
          <button type="button" role="menuitem" disabled={!canMonitor} onClick={() => setAdding("quick")}>
            Quick Add
          </button>
          <Link role="menuitem" to="/classic/patientRegistration/patientRegistrationDashboard">
            Normal Add
          </Link>
          <button type="button" role="menuitem" disabled={!canMonitor} onClick={() => setAdding("report")}>
            Create With Report
          </button>
        </Menu>
      ) : null}
      {onSettings && access.canWrite("compliance.settings.change") ? (
        <button type="button" className="cc-btn" onClick={onSettings}>
          <Settings size={16} aria-hidden />
          Settings
        </button>
      ) : null}
      {adding ? <QuickAddDialog withReport={adding === "report"} onClose={() => setAdding(null)} /> : null}
    </span>
  );
}
