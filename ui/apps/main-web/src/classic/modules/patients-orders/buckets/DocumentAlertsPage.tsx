import { useQueries } from "@tanstack/react-query";
import { Bell, FileText, User } from "lucide-react";
import { useMemo } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchNeeds, STATUS_LABEL, type Order, type PaperNeed } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, StatusChip, type GridColumn } from "../../../components";
import { lastFirst, mdy, phone, words } from "../shared/format";
import { useBranches, useContacts, usePeople } from "../shared/lookups";
import { orderPath, ownerOf, patientPath, useOrders } from "./orderGrid";
import "./buckets.css";

/**
 * The old "Document Alerts" bucket: open orders with a document alert, which here means
 * paperwork the order needs that is missing, not yet valid, or about to expire. The bell
 * shows how many; its tooltip and the "Alerts" column say which.
 */

interface Row {
  order: Order;
  alerts: PaperNeed[];
}

const alertText = (need: PaperNeed) =>
  `${words(need.kind)}${need.item_code ? ` (${need.item_code})` : ""}: ${need.paper ? (need.expiring ? "expiring" : words(need.paper.state)) : "missing"}`;

export function DocumentAlertsPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const people = usePeople();
  const branches = useBranches();
  const orders = useOrders("open", { status: "open" });
  const list = useMemo(() => (orders.data?.rows ?? []).slice(0, 200), [orders.data]);
  const needs = useQueries({
    queries: list.map((order) => ({
      queryKey: ["classic", "po", "needs", tenant.id, order.id],
      retry: false,
      staleTime: 60_000,
      queryFn: async () => {
        try {
          return await fetchNeeds(tenant.id, order.id);
        } catch {
          return [] as PaperNeed[];
        }
      },
    })),
  });
  const rows: Row[] = list
    .map((order, index) => ({ order, alerts: (needs[index]?.data ?? []).filter((need) => !need.valid || need.expiring) }))
    .filter((row) => row.alerts.length > 0);
  const contacts = useContacts(rows.map((row) => row.order.contact_id));
  const columns: GridColumn<Row>[] = [
    {
      id: "alertIdStr",
      header: "Bell",
      width: 60,
      value: (row) => row.alerts.length,
      cell: (row) => (
        <span title={row.alerts.map(alertText).join("\n")} style={{ color: "var(--cc-error)", display: "inline-flex", gap: 2, alignItems: "center" }}>
          <Bell size={14} aria-hidden />
          {row.alerts.length}
        </span>
      ),
    },
    { id: "patientNm", header: "Patient Name", value: (row) => lastFirst(contacts.get(row.order.contact_id)) },
    { id: "patientDOB", header: "Patient DOB", value: (row) => mdy(contacts.get(row.order.contact_id)?.dob) },
    { id: "orderNo", header: "Order #", value: (row) => row.order.number },
    { id: "orderType", header: "Order Type", value: (row) => words(row.order.order_type) },
    {
      id: "currWorkflowDsc",
      header: "Workflow Status",
      value: (row) => STATUS_LABEL[row.order.status] ?? row.order.status,
      cell: (row) => <StatusChip status={row.order.status} label={STATUS_LABEL[row.order.status]} />,
    },
    { id: "alerts", header: "Alerts", value: (row) => row.alerts.map(alertText).join("; ") },
    { id: "assignedEmpName", header: "Assigned To", value: (row) => people.nameOf(row.order.assignee_id) },
    { id: "orderOwner", header: "Order Owner", value: (row) => people.nameOf(ownerOf(row.order)) },
    { id: "orderBranch", header: "Order Branch", value: (row) => branches.nameOf(row.order.branch_id) },
    { id: "orderLegacyId", header: "Order Legacy Id", value: (row) => row.order.external_id, hidden: true },
    { id: "orderCreatedDt", header: "Created On", value: (row) => mdy(row.order.created_at) },
    { id: "patientPhoneNo", header: "Phone#", value: (row) => phone(contacts.get(row.order.contact_id)?.phone) },
    { id: "patientMobileNo", header: "Cell Phone#", value: (row) => phone(contacts.get(row.order.contact_id)?.mobile) },
    { id: "patientWorkPhone", header: "Work Phone#", value: (row) => phone(contacts.get(row.order.contact_id)?.work_phone), hidden: true },
    { id: "dtNeeded", header: "Date Needed", value: (row) => mdy(row.order.needed_date) },
    { id: "orderSetupDt", header: "Setup Date", value: (row) => mdy(row.order.order_date) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
          <button type="button" className="cc-icon-button" title="Order" aria-label={`Open order ${row.order.number}`} onClick={() => void navigate(orderPath(row.order.id))}>
            <FileText size={16} aria-hidden />
          </button>
          <button type="button" className="cc-icon-button" title="Patient" aria-label={`Open patient of order ${row.order.number}`} onClick={() => void navigate(patientPath(row.order.contact_id))}>
            <User size={16} aria-hidden />
          </button>
        </span>
      ),
    },
  ];
  const checking = needs.some((need) => need.isPending);
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="Document Alerts"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.order.id}
        loading={orders.isPending || checking}
        error={orders.error ? messageOf(orders.error) : undefined}
        onRowClick={(row) => void navigate(orderPath(row.order.id))}
        storageKey="classic.po.documentAlerts"
      />
    </div>
  );
}
