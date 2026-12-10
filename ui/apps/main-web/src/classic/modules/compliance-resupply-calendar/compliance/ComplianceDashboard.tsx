import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  CalendarDays,
  CalendarPlus,
  CircleCheck,
  CircleX,
  FileQuestion,
  HeartPulse,
  TriangleAlert,
  Wind,
  X,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchSettings, saveSettings } from "../../../../features/compliance/api";
import { messageOf } from "../../../../lib/api";
import { Checkbox, Dialog, LoadState, useClassicAccess, useClassicHeader, useClassicToast } from "../../../components";
import { ComplianceHeaderActions } from "./ComplianceHeader";
import {
  BUCKETS,
  COMPLIANCE_BASE,
  FILTER_KEYS,
  fetchBucketDevices,
  filterQuery,
  filtersFrom,
  useBranchNames,
  useFilterChoices,
  type Bucket,
  type DeviceFilters,
} from "./data";
import "./compliance.css";

/**
 * The old Compliance Dashboard: rows of bucket cards, each a count that opens the bucket's
 * patient compliance dashboard, and a filter side panel opened from the title bar.
 *
 * The old buckets were set per client. Here: Compliant, Non-Compliant and At Risk count the
 * monitored devices by status; the day buckets count the devices still in their trial by
 * days since setup; No Data, Ad hoc, Therapy Issues, AHI Issues and Central Apnea are
 * worked out by the API from the usage kept, the maker's link and the therapy detail. The
 * filter (doctor, branch, insurance, manufacturer, technician, insurance group) narrows
 * every count and is carried into the bucket opened.
 */

const ICON: Record<string, ReactNode> = {
  CMPL: <CircleCheck size={20} aria-hidden />,
  NCMPL: <CircleX size={20} aria-hidden />,
  RISK: <TriangleAlert size={20} aria-hidden />,
  ND: <FileQuestion size={20} aria-hidden />,
  ADS: <CalendarPlus size={20} aria-hidden />,
  TH: <Activity size={20} aria-hidden />,
  AHI: <HeartPulse size={20} aria-hidden />,
  centralApnea: <Wind size={20} aria-hidden />,
};

export const bucketIcon = (id: string) => ICON[id] ?? <CalendarDays size={20} aria-hidden />;

function BucketCard({ bucket, filters }: { bucket: Bucket; filters: DeviceFilters }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "compliance", "bucket", tenant.id, bucket.id, filters],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchBucketDevices(tenant.id, bucket, { limit: 1, filters }).then((found) => found.total),
  });
  const shown = count.isError ? "!" : count.data === undefined ? "…" : count.data.toLocaleString();
  return (
    <Link className="cc-bucket" data-tone={bucket.tone} to={`${COMPLIANCE_BASE}/patientComplianceDashboard/${bucket.id}${filterQuery(filters)}`}>
      <span className="ccm-bucket-icon">{bucketIcon(bucket.id)}</span>
      <span className="ccm-bucket-text">
        <span className="cc-bucket-label">{bucket.label}</span>
      </span>
      <span
        className="cc-bucket-count"
        aria-label={`${bucket.label}: ${count.data ?? (count.isError ? "not available" : "loading")}`}
        title={count.isError ? messageOf(count.error) : undefined}
      >
        {shown}
      </span>
    </Link>
  );
}

const FILTERS: { key: (typeof FILTER_KEYS)[number]; label: string; choices: "doctors" | "branches" | "payers" | "makers" | "technicians" | "plan_types" }[] = [
  { key: "prescriber_npi", label: "Ordering Doctor", choices: "doctors" },
  { key: "branch_id", label: "Branch Office", choices: "branches" },
  { key: "payer_id", label: "Insurance Provider", choices: "payers" },
  { key: "maker", label: "Manufacturer", choices: "makers" },
  { key: "technician_id", label: "Technician", choices: "technicians" },
  { key: "plan_type", label: "Insurance Group", choices: "plan_types" },
];

/** The old filter side panel: a list of filter kinds on the left, the choices of the one
 *  picked on the right (from the live devices, with how many each has). Apply narrows
 *  every bucket's count. */
function FilterPanel({ filters, onApply, onClose }: { filters: DeviceFilters; onApply: (filters: DeviceFilters) => void; onClose: () => void }) {
  const [picked, setPicked] = useState(FILTERS[0]!);
  const [draft, setDraft] = useState<DeviceFilters>(filters);
  const [search, setSearch] = useState("");
  const choices = useFilterChoices();
  const branches = useBranchNames();
  const options = (choices.data?.[picked.choices] ?? []).map((choice) => ({
    ...choice,
    label: picked.key === "branch_id" ? branches.name(choice.value) || choice.label : choice.label,
  }));
  const shown = options.filter((choice) => choice.label.toLowerCase().includes(search.trim().toLowerCase()));
  const chosen = (key: (typeof FILTER_KEYS)[number]) => Boolean(draft[key]);
  return (
    <aside className="ccm-filter" aria-label="Filter">
      <div className="ccm-filter-head">
        <span>Filter</span>
        <span style={{ marginLeft: "auto" }} />
        <button type="button" className="cc-icon-button" aria-label="Close filter" onClick={onClose}>
          <X size={18} aria-hidden />
        </button>
      </div>
      <div className="ccm-filter-body">
        <ul className="ccm-filter-cats">
          {FILTERS.map((kind) => (
            <li key={kind.key}>
              <button
                type="button"
                aria-pressed={picked.key === kind.key}
                onClick={() => {
                  setPicked(kind);
                  setSearch("");
                }}
              >
                {kind.label}
                {chosen(kind.key) ? " (1)" : ""}
              </button>
            </li>
          ))}
        </ul>
        <div className="ccm-filter-options">
          <p>
            <strong>{picked.label}</strong>
          </p>
          <input type="search" aria-label={`Search ${picked.label}`} placeholder="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
          <LoadState loading={choices.isPending} error={choices.error} onRetry={() => void choices.refetch()}>
            {shown.length ? (
              <ul role="radiogroup" aria-label={picked.label}>
                {shown.map((choice) => (
                  <li key={choice.value}>
                    <label>
                      <input
                        type="radio"
                        name={picked.key}
                        checked={draft[picked.key] === choice.value}
                        onChange={() => setDraft({ ...draft, [picked.key]: choice.value })}
                      />{" "}
                      {choice.label} ({choice.count})
                    </label>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="ccm-note-line">No Records Found.</p>
            )}
          </LoadState>
        </div>
      </div>
      <div className="ccm-filter-foot">
        <button
          type="button"
          className="cc-btn cc-btn-stroked"
          onClick={() => {
            setDraft({});
            onApply({});
          }}
        >
          Reset
        </button>
        <button type="button" className="cc-btn" onClick={() => onApply(draft)}>
          Apply
        </button>
      </div>
    </aside>
  );
}

/** Coaching messages and Needs you items for devices at risk or not met. */
function SettingsDialog({ onClose }: { onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const settings = useQuery({ queryKey: ["classic", "compliance", "settings", tenant.id], retry: false, queryFn: () => fetchSettings(tenant.id) });
  const [form, setForm] = useState<{ coaching: boolean; alerts: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const shown = form ?? (settings.data ? { coaching: settings.data.coaching, alerts: settings.data.alerts } : null);
  const save = async () => {
    if (!shown) return;
    setBusy(true);
    try {
      const saved = await saveSettings(tenant.id, { coaching: shown.coaching, alerts: shown.alerts });
      client.setQueryData(["classic", "compliance", "settings", tenant.id], saved);
      toast.success("Compliance settings saved successfully.");
      onClose();
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Compliance Settings"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={!shown || busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <LoadState loading={settings.isPending} error={settings.error} onRetry={() => void settings.refetch()}>
        {shown ? (
          <>
            <Checkbox label="Send coaching messages to a patient whose device is at risk" checked={shown.coaching} onChange={(event) => setForm({ ...shown, coaching: event.target.checked })} />
            <Checkbox label="Raise a Needs you item when a device is at risk or not met" checked={shown.alerts} onChange={(event) => setForm({ ...shown, alerts: event.target.checked })} />
            <p className="ccm-note-line">Device maker&apos;s system: {settings.data?.connected ? "Connected" : "Not connected (usage is typed from reports)"}</p>
          </>
        ) : null}
      </LoadState>
    </Dialog>
  );
}

export function ComplianceDashboard() {
  const access = useClassicAccess();
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = useMemo(() => filtersFrom(searchParams), [searchParams]);
  const [filterOpen, setFilterOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const header = useMemo(
    () => ({
      actions: (
        <ComplianceHeaderActions onFilter={() => setFilterOpen((open) => !open)} filterActive={filterOpen} onSettings={() => setSettingsOpen(true)} />
      ),
    }),
    [filterOpen],
  );
  useClassicHeader(header);
  const lines = [1, 2, 3].map((line) => BUCKETS.filter((bucket) => bucket.line === line));
  if (!access.can("compliance.see")) {
    return <div className="cc-alert" data-tone="error">You do not have access to the compliance dashboard.</div>;
  }
  return (
    <div className="ccm-dashboard">
      {lines.map((buckets, index) => (
        <div key={index} className="cc-buckets ccm-bucket-row" role="group" aria-label={`Bucket row ${index + 1}`}>
          {buckets.map((bucket) => (
            <BucketCard key={bucket.id} bucket={bucket} filters={filters} />
          ))}
        </div>
      ))}
      {filterOpen ? (
        <FilterPanel
          filters={filters}
          onApply={(next) => {
            setSearchParams(new URLSearchParams(filterQuery(next).slice(1)));
            setFilterOpen(false);
          }}
          onClose={() => setFilterOpen(false)}
        />
      ) : null}
      {settingsOpen ? <SettingsDialog onClose={() => setSettingsOpen(false)} /> : null}
    </div>
  );
}
