import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchPolicies, type Policy } from "../../../../features/coverage/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, SelectField, StatusChip, useClassicHeader, type GridColumn } from "../../../components";
import { daysFromToday, lastFirst, mdy, words } from "../shared/format";
import { useContacts } from "../shared/lookups";
import { patientPath } from "./orderGrid";
import "./buckets.css";

/**
 * The old "Expiring Insurance Info" bucket: patients' policies whose end date is near or
 * past, with the policy's status, level, payer, numbers, plan and dates. A row opens the
 * patient. The API has no "ends within" filter, so active policies are read and narrowed
 * here.
 */

export const LEVEL: Record<string, string> = { P: "Primary", S: "Secondary", T: "Tertiary" };
export const RELATIONSHIP: Record<string, string> = { S: "Self", SP: "Spouse", C: "Child", O: "Other" };

const WITHIN = [
  { value: "30", label: "30 Days" },
  { value: "60", label: "60 Days" },
  { value: "90", label: "90 Days" },
  { value: "expired", label: "Expired" },
];

async function allPolicies(tenantId: string): Promise<Policy[]> {
  const rows: Policy[] = [];
  for (let offset = 0; offset < 1000; offset += 200) {
    const page = await fetchPolicies(tenantId, { limit: 200, offset });
    rows.push(...page.rows);
    if (rows.length >= page.total || page.rows.length < 200) break;
  }
  return rows;
}

interface Row {
  policy: Policy;
  name: string;
  days: number;
}

const COLUMNS: GridColumn<Row>[] = [
  {
    id: "status",
    header: "Status",
    width: 100,
    value: (row) => (row.days < 0 ? "Expired" : "Expiring"),
    cell: (row) => <StatusChip status={row.days < 0 ? "expired" : "expiring"} label={row.days < 0 ? "Expired" : "Expiring"} tone={row.days < 0 ? "error" : "warning"} />,
    filter: { options: [{ value: "Expired", label: "Expired" }, { value: "Expiring", label: "Expiring" }] },
  },
  { id: "level", header: "Insurance Type", value: (row) => LEVEL[row.policy.level] ?? row.policy.level },
  { id: "patientNm", header: "Patient Name", value: (row) => row.name },
  { id: "payer", header: "Insurance Name", value: (row) => row.policy.payer_name },
  { id: "member", header: "Policy No", value: (row) => row.policy.member_id },
  { id: "group", header: "Group Number", value: (row) => row.policy.group_number },
  { id: "planType", header: "Plan Type", value: (row) => words(row.policy.plan_type) || row.policy.plan_name },
  { id: "starts", header: "Start Date", value: (row) => mdy(row.policy.starts) },
  { id: "ends", header: "End Date", value: (row) => mdy(row.policy.ends) },
  { id: "relationship", header: "Relationship", value: (row) => RELATIONSHIP[row.policy.relationship] ?? row.policy.relationship },
];

export function InsuranceExpiryPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [within, setWithin] = useState("30");
  const header = useMemo(() => ({ title: "Expiring Insurance Info" }), []);
  useClassicHeader(header);
  const policies = useQuery({ queryKey: ["classic", "po", "policies", tenant.id], retry: false, queryFn: () => allPolicies(tenant.id) });
  const near = useMemo(
    () =>
      (policies.data ?? [])
        .map((policy) => ({ policy, days: daysFromToday(policy.ends) }))
        .filter((entry): entry is { policy: Policy; days: number } => entry.days !== null)
        .filter((entry) => (within === "expired" ? entry.days < 0 : entry.days >= 0 && entry.days <= Number(within))),
    [policies.data, within],
  );
  const contacts = useContacts(near.map((entry) => entry.policy.contact_id));
  const rows: Row[] = near.map((entry) => ({ ...entry, name: lastFirst(contacts.get(entry.policy.contact_id)) }));
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="Expiring Insurance Info"
        columns={COLUMNS}
        rows={rows}
        rowKey={(row) => row.policy.id}
        loading={policies.isPending}
        error={policies.error ? messageOf(policies.error) : undefined}
        onRowClick={(row) => void navigate(patientPath(row.policy.contact_id))}
        storageKey="classic.po.insuranceExpiry"
        toolbar={
          <SelectField label="Expiring Within" options={WITHIN} value={within} onChange={(event) => setWithin(event.target.value)} />
        }
      />
    </div>
  );
}
