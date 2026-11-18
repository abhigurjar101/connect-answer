import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router";

import { messageOf } from "../../lib/api";
import type { Branch, Section } from "./types";
import { formatAddress } from "@connect/utilities";
import {
  actOnTenant,
  formatWhen,
  getTenant,
  staffActions,
  statusLabels,
  statusTones,
  type AuditEntry,
  type StaffActionChoice,
  type TenantDetail,
} from "./api";
import { EnterpriseDataGrid, useLocalPaging, type Column } from "@connect/data-grid";
import { ReasonDialog } from "./ReasonDialog";
import { useStaff } from "../../app/staffAuth";

const sectionStatus: Record<string, string> = {
  completed: "Completed",
  pending: "Pending",
  skipped: "Skipped",
  coming_soon: "With our team",
};

const sectionTones: Record<string, string> = {
  completed: "done",
  pending: "progress",
  skipped: "off",
  coming_soon: "off",
};

interface Person {
  key: string;
  name: string;
  email: string;
  role: string;
  joined: boolean;
}

const sectionColumns: Column<Section>[] = [
  { key: "title", header: "Step", render: (section) => <strong>{section.title}</strong> },
  {
    key: "required",
    header: "Needed to go live",
    render: (section) => (section.required ? "Required" : "Optional"),
  },
  {
    key: "status",
    header: "Status",
    render: (section) => (
      <span className="ad-chip" data-tone={sectionTones[section.status]}>
        {sectionStatus[section.status] ?? section.status}
      </span>
    ),
  },
];

const branchColumns: Column<Branch>[] = [
  { key: "name", header: "Branch", render: (branch) => <strong>{branch.name}</strong> },
  {
    key: "address",
    header: "Address",
    render: (branch) => formatAddress(branch.address) || "No address",
  },
];

const peopleColumns: Column<Person>[] = [
  { key: "name", header: "Name", render: (person) => <strong>{person.name}</strong> },
  { key: "email", header: "Email", render: (person) => person.email },
  { key: "role", header: "Role", render: (person) => person.role },
  {
    key: "state",
    header: "Status",
    render: (person) => (
      <span className="ad-chip" data-tone={person.joined ? "done" : "progress"}>
        {person.joined ? "Joined" : "Invited"}
      </span>
    ),
  },
];

const historyColumns: Column<AuditEntry>[] = [
  { key: "when", header: "When", render: (entry) => formatWhen(entry.occurred_at) },
  { key: "who", header: "Who", render: (entry) => entry.actor_email },
  { key: "action", header: "Action", render: (entry) => <strong>{entry.action}</strong> },
  { key: "reason", header: "Reason", render: (entry) => entry.reason },
];

export function TenantDetailPage() {
  const { tenantId = "" } = useParams();
  const { call, can } = useStaff();
  const [data, setData] = useState<TenantDetail | null>(null);
  const [error, setError] = useState("");
  const [chosen, setChosen] = useState<StaffActionChoice | null>(null);
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let current = true;
    setData(null);
    setError("");
    getTenant(call, tenantId)
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call, tenantId]);

  const people = useMemo<Person[] | null>(
    () =>
      data
        ? [
            ...data.members.map((member) => ({
              key: member.user_id,
              name: member.full_name || member.email,
              email: member.email,
              role: member.role_label,
              joined: true,
            })),
            ...data.invitations.map((invitation) => ({
              key: invitation.id,
              name: "Not joined yet",
              email: invitation.email,
              role: invitation.role_label,
              joined: false,
            })),
          ]
        : null,
    [data],
  );

  const sections = useLocalPaging(data?.sections ?? null);
  const branches = useLocalPaging(data?.branches ?? null);
  const peoplePaged = useLocalPaging(people);
  const history = useLocalPaging(data?.history ?? null);

  const confirm = async (reason: string) => {
    if (!chosen) return;
    setBusy(true);
    setActionError("");
    setNotice("");
    try {
      setData(await actOnTenant(call, tenantId, chosen.action, reason));
      setNotice(`${chosen.label}: done and recorded in the audit log.`);
      setChosen(null);
    } catch (caught) {
      setActionError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const back = (
    <Link className="ad-back" to="/admin">
      ← All organizations
    </Link>
  );

  if (!data) {
    return (
      <>
        {back}
        <div className="ad-card ad-card-pad">
          <h1>Organization</h1>
          <p className={error ? "ad-error" : "ad-sub"} role={error ? "alert" : "status"}>
            {error || "Loading..."}
          </p>
        </div>
      </>
    );
  }

  const { tenant, profile } = data;
  const available = staffActions.filter(
    (item) => item.from.includes(tenant.lifecycle_status) && can(item.permission),
  );

  return (
    <>
      {back}
      <div className="ad-head">
        <div>
          <h1>{tenant.name}</h1>
          <p className="ad-sub">
            {tenant.code} · {tenant.organization_type_label}
          </p>
        </div>
        <span className="ad-chip" data-tone={statusTones[tenant.lifecycle_status]}>
          {statusLabels[tenant.lifecycle_status] ?? tenant.lifecycle_status}
        </span>
      </div>

      <p className="ad-notice" role="status">
        {notice}
      </p>

      <div className="ad-detail">
        <div>
          <div className="ad-card">
            <div className="ad-card-head">
              <h2>Setup</h2>
              <span className="ad-muted">{data.percent}% complete</span>
            </div>
            <EnterpriseDataGrid
              caption="Setup steps"
              columns={sectionColumns}
              rows={sections.visible}
              rowKey={(section) => section.key}
              total={sections.total}
              paging={sections.paging}
              onPaging={sections.setPaging}
              empty="No setup steps."
            />
          </div>

          <div className="ad-card">
            <div className="ad-card-head">
              <h2>People</h2>
            </div>
            <EnterpriseDataGrid
              caption="People"
              columns={peopleColumns}
              rows={peoplePaged.visible}
              rowKey={(person) => person.key}
              total={peoplePaged.total}
              paging={peoplePaged.paging}
              onPaging={peoplePaged.setPaging}
              empty="Nobody yet."
            />
          </div>

          <div className="ad-card">
            <div className="ad-card-head">
              <h2>Branches</h2>
            </div>
            <EnterpriseDataGrid
              caption="Branches"
              columns={branchColumns}
              rows={branches.visible}
              rowKey={(branch) => branch.id}
              total={branches.total}
              paging={branches.paging}
              onPaging={branches.setPaging}
              empty="No branches."
            />
          </div>

          <div className="ad-card">
            <div className="ad-card-head">
              <h2>History</h2>
            </div>
            <EnterpriseDataGrid
              caption="History"
              columns={historyColumns}
              rows={history.visible}
              rowKey={(entry) => entry.id}
              total={history.total}
              paging={history.paging}
              onPaging={history.setPaging}
              empty="No staff actions yet."
            />
          </div>
        </div>

        <aside className="ad-aside" aria-label="Actions and profile">
          <div className="ad-card ad-card-pad">
            <h2>Actions</h2>
            {available.length === 0 ? (
              <p className="ad-muted">Nothing to do in this status with your role.</p>
            ) : (
              <div className="ad-actions">
                <p className="ad-muted">Each action asks for a reason and is recorded.</p>
                {available.map((item) => (
                  <button
                    key={item.action}
                    type="button"
                    className={item.action === "approve" ? "ad-button" : "ad-button ad-button-quiet"}
                    onClick={() => {
                      setActionError("");
                      setNotice("");
                      setChosen(item);
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="ad-card ad-card-pad">
            <h2>Profile</h2>
            <dl className="ad-facts">
              <dt>Registered</dt>
              <dd>{formatWhen(tenant.created_at)}</dd>
              <dt>Approved</dt>
              <dd>{tenant.approved_at ? formatWhen(tenant.approved_at) : "Not yet"}</dd>
              <dt>Legal name</dt>
              <dd>{profile.legal_name || "Not given"}</dd>
              <dt>Tax ID</dt>
              <dd>{profile.tax_id || "Not given"}</dd>
              <dt>NPI</dt>
              <dd>{profile.npi || "Not given"}</dd>
              <dt>Address</dt>
              <dd>{formatAddress(profile.address) || "Not given"}</dd>
              <dt>Go-live date</dt>
              <dd>{profile.go_live_date ?? "Not given"}</dd>
            </dl>
          </div>
        </aside>
      </div>

      <ReasonDialog
        title={chosen ? `${chosen.label}: ${tenant.name}` : null}
        note={chosen?.note ?? ""}
        confirmLabel={chosen ? `Confirm: ${chosen.label}` : "Confirm"}
        busy={busy}
        error={actionError}
        onCancel={() => setChosen(null)}
        onConfirm={(reason) => void confirm(reason)}
      />
    </>
  );
}
