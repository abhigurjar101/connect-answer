import { useQueries, useQuery } from "@tanstack/react-query";
import { FileText, History, MessageSquare } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { AUTH_STATUS, fetchAuthorizations, fetchPolicies, type Authorization, type Policy } from "../../../../features/coverage/api";
import { fetchOrder, STATUS_LABEL, type Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, SelectField, StatusChip, type GridColumn } from "../../../components";
import { orderPath, USER } from "../buckets/orderGrid";
import { lastFirst, mdy } from "../shared/format";
import { useContacts } from "../shared/lookups";
import { ParAuditDialog, ParLogDialog } from "./parParts";
import "../buckets/buckets.css";

/**
 * The old PAR bucket (Dashboard > PAR): every prior authorization with its number, status,
 * dates, patient, order, insurance and who authorized it. The insurance type, status and
 * policy number are the patient's policy with the PAR's payer. A row opens the PAR; the
 * Action column opens the order, the PAR audit and the communication log.
 */

const LEVEL: Record<string, string> = { P: "Primary", S: "Secondary", T: "Tertiary" };

/** The policies of the patients behind a list of PARs, one call per patient, cached. */
function usePolicies(contactIds: string[]) {
  const { tenant } = useWorkspace();
  const unique = [...new Set(contactIds)];
  const results = useQueries({
    queries: unique.map((id) => ({
      queryKey: ["classic", "po", "policies", tenant.id, id],
      retry: false,
      staleTime: 60_000,
      queryFn: async (): Promise<Policy[]> => {
        try {
          return (await fetchPolicies(tenant.id, { contact_id: id, inactive: true, limit: 50 })).rows;
        } catch {
          return [];
        }
      },
    })),
  });
  const byContact = new Map<string, Policy[]>();
  unique.forEach((id, index) => byContact.set(id, results[index]?.data ?? []));
  return byContact;
}

export const parPath = (id: string) => `${USER}/pars/${id}`;

async function allAuthorizations(tenantId: string, status: string): Promise<Authorization[]> {
  const rows: Authorization[] = [];
  for (let offset = 0; offset < 1000; offset += 200) {
    const page = await fetchAuthorizations(tenantId, { ...(status ? { status } : {}), limit: 200, offset });
    rows.push(...page.rows);
    if (rows.length >= page.total || page.rows.length < 200) break;
  }
  return rows;
}

/** The orders behind a list of PARs, one call per order, cached. */
export function useOrdersById(ids: string[]) {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids)];
  const results = useQueries({
    queries: unique.map((id) => ({
      queryKey: ["classic", "po", "order", tenant.id, id],
      retry: false,
      staleTime: 60_000,
      queryFn: async (): Promise<Order | null> => {
        try {
          return await fetchOrder(tenant.id, id);
        } catch {
          return null;
        }
      },
    })),
  });
  const byId = new Map<string, Order>();
  unique.forEach((id, index) => {
    const found = results[index]?.data;
    if (found) byId.set(id, found);
  });
  return byId;
}

export function ParBucketPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [status, setStatus] = useState("");
  const [audit, setAudit] = useState<Authorization | null>(null);
  const [log, setLog] = useState<Authorization | null>(null);
  const pars = useQuery({ queryKey: ["classic", "po", "pars", tenant.id, status], retry: false, queryFn: () => allAuthorizations(tenant.id, status) });
  const rows = pars.data ?? [];
  const orders = useOrdersById(rows.map((row) => row.order_id));
  const contacts = useContacts([...orders.values()].map((order) => order.contact_id));
  const patientOf = (row: Authorization) => {
    const order = orders.get(row.order_id);
    return order ? lastFirst(contacts.get(order.contact_id)) : "";
  };
  const policies = usePolicies([...orders.values()].map((order) => order.contact_id));
  const policyOf = (row: Authorization): Policy | undefined => {
    const order = orders.get(row.order_id);
    const found = order ? (policies.get(order.contact_id) ?? []) : [];
    const payers = found.filter((policy) => policy.payer_id === row.payer_id);
    return payers.find((policy) => policy.in_force) ?? payers.find((policy) => policy.active) ?? payers[0];
  };
  const policyStatus = (policy: Policy | undefined) => (!policy ? "" : policy.in_force ? "Active" : policy.active ? "Not in force" : "Inactive");
  const columns: GridColumn<Authorization>[] = [
    { id: "parNo", header: "PAR No", value: (row) => row.number || row.reference || "-" },
    {
      id: "parStatus",
      header: "PAR Status",
      value: (row) => AUTH_STATUS[row.status] ?? row.status,
      cell: (row) => <StatusChip status={row.status} label={AUTH_STATUS[row.status]} />,
      filter: { options: Object.values(AUTH_STATUS).map((label) => ({ value: label, label })) },
    },
    { id: "startDate", header: "Start Date", value: (row) => mdy(row.starts) },
    { id: "endDate", header: "End Date", value: (row) => mdy(row.ends) },
    { id: "patientNm", header: "Patient Name", value: patientOf },
    { id: "orderNo", header: "Order #", value: (row) => orders.get(row.order_id)?.number ?? "" },
    {
      id: "workflowStatus",
      header: "Workflow Status",
      value: (row) => {
        const order = orders.get(row.order_id);
        return order ? (STATUS_LABEL[order.status] ?? order.status) : "";
      },
    },
    { id: "insuranceType", header: "Insurance Type", value: (row) => LEVEL[policyOf(row)?.level ?? ""] ?? "", hidden: true },
    { id: "insuranceStatus", header: "Insurance Status", value: (row) => policyStatus(policyOf(row)), hidden: true },
    { id: "insuranceProvider", header: "Insurance Provider", value: (row) => row.payer_name },
    { id: "policyNo", header: "Policy No", value: (row) => policyOf(row)?.member_id ?? "", hidden: true },
    { id: "authorizedBy", header: "Authorized By", value: (row) => row.authorized_by ?? "", hidden: true },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
          <button type="button" className="cc-icon-button" title="Order" aria-label={`Open order of PAR ${row.number}`} onClick={() => void navigate(orderPath(row.order_id))}>
            <FileText size={16} aria-hidden />
          </button>
          <button type="button" className="cc-icon-button" title="PAR Audit" aria-label={`PAR audit of ${row.number}`} onClick={() => setAudit(row)}>
            <History size={16} aria-hidden />
          </button>
          <button type="button" className="cc-icon-button" title="Communication" aria-label={`Communication of PAR ${row.number}`} onClick={() => setLog(row)}>
            <MessageSquare size={16} aria-hidden />
          </button>
        </span>
      ),
    },
  ];
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="PAR"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        loading={pars.isPending}
        error={pars.error ? messageOf(pars.error) : undefined}
        onRowClick={(row) => void navigate(parPath(row.id))}
        storageKey="classic.po.pars"
        toolbar={
          <SelectField
            label="PAR Status"
            placeholder="All"
            options={Object.entries(AUTH_STATUS).map(([value, label]) => ({ value, label }))}
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          />
        }
      />
      {audit ? <ParAuditDialog authorizationId={audit.id} onClose={() => setAudit(null)} /> : null}
      {log ? <ParLogDialog authorizationId={log.id} onClose={() => setLog(null)} /> : null}
    </div>
  );
}
