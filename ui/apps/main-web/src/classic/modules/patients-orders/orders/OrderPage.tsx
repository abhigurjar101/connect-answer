import { ChevronsLeft, ChevronsRight, ClipboardCheck, FileCheck2, FileSearch, FileText, MessagesSquare, NotebookPen, Receipt, ScanSearch, ScrollText, ShieldCheck, Stethoscope, Truck, Settings2, Stamp } from "lucide-react";
import { useMemo, useState, type ComponentType } from "react";
import { useParams, useSearchParams } from "react-router";

import { ContextPanel } from "../../../../features/intelligence";
import { LoadState, useClassicAccess, useClassicHeader } from "../../../components";
import "../shared/po.css";
import { RecordNotes } from "../shared/RecordNotes";
import { ClinicalInfoTab } from "./ClinicalInfoTab";
import { CmnTab } from "./CmnTab";
import { useOrder, usePatient } from "./data";
import { DeliveryTab } from "./DeliveryTab";
import { InsuranceTab } from "./InsuranceTab";
import { AuditTab, ClaimsTab, CommunicationsTab, DocumentsTab, SummaryTab, ValidationsTab } from "./MoreTabs";
import { OrderHeader } from "./OrderHeader";
import { OrderInfoTab } from "./OrderInfoTab";
import "./orders.css";
import { ParTab } from "./ParTab";

/**
 * The old order page (`orders/:id`): the patient and order headers, then the order's tabs
 * down the left (they fold to icons) and the open tab on the right. The open tab is kept in
 * the address (`?tab=orderInfo`) so a link or refresh opens the same tab.
 */

interface OrderTab {
  id: string;
  label: string;
  icon: ComponentType<{ size?: number; "aria-hidden"?: boolean }>;
  hidden?: boolean;
}

export function OrderPage() {
  const { orderId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const access = useClassicAccess();
  const order = useOrder(orderId);
  const patient = usePatient(order.data?.contact_id);
  const [folded, setFolded] = useState(false);
  const header = useMemo(() => ({ title: order.data ? `Order Info - ${order.data.number}` : "Order Info" }), [order.data]);
  useClassicHeader(header);

  const tabs: OrderTab[] = [
    { id: "orderSummary", label: "Summary", icon: Receipt },
    { id: "orderInfo", label: "Order Information", icon: Settings2 },
    { id: "clinicalInfo", label: "Clinical Information", icon: Stethoscope },
    { id: "insVerification", label: "Insurance Verification", icon: ShieldCheck, hidden: !access.can("coverage.see") },
    { id: "deliveryInst", label: "Delivery Instructions", icon: Truck },
    { id: "cmnRx", label: "Rx/CMN", icon: FileCheck2 },
    { id: "par", label: "PAR", icon: Stamp, hidden: !access.can("coverage.see") },
    { id: "documents", label: "Documents", icon: FileText, hidden: !access.can("documents.see") },
    { id: "communications", label: "Communication", icon: MessagesSquare },
    { id: "orderNotes", label: "Order Notes", icon: NotebookPen, hidden: !access.can("workqueue.see") },
    { id: "validations", label: "Billing Validations", icon: ClipboardCheck },
    { id: "invoices", label: "Claims", icon: ScrollText, hidden: !access.can("billing.see") },
    { id: "orderAudit", label: "Order Audit", icon: FileSearch },
    { id: "intelligence", label: "Connect Intelligence", icon: ScanSearch, hidden: !access.can("intelligence.see") },
  ];
  const shown = tabs.filter((tab) => !tab.hidden);
  const current = shown.find((tab) => tab.id === params.get("tab")) ?? shown.find((tab) => tab.id === "orderInfo")!;
  const canChange = access.canWrite("orders.change");

  const body = () => {
    const found = order.data!;
    const person = patient.data;
    switch (current.id) {
      case "orderSummary":
        return <SummaryTab order={found} patient={person} />;
      case "clinicalInfo":
        return <ClinicalInfoTab order={found} canChange={canChange} />;
      case "insVerification":
        return <InsuranceTab order={found} canChange={canChange} />;
      case "deliveryInst":
        return <DeliveryTab order={found} canChange={canChange} />;
      case "cmnRx":
        return <CmnTab order={found} canChange={canChange} />;
      case "par":
        return <ParTab order={found} canChange={access.canWrite("coverage.records.change")} />;
      case "documents":
        return <DocumentsTab order={found} canChange={access.canWrite("documents.change")} />;
      case "communications":
        return <CommunicationsTab order={found} canChange={canChange} />;
      case "orderNotes":
        return <RecordNotes records={[{ type: "order", id: found.id, tag: "Order Note" }]} />;
      case "validations":
        return <ValidationsTab order={found} />;
      case "invoices":
        return <ClaimsTab order={found} canChange={access.canWrite("billing.claims.change")} />;
      case "orderAudit":
        return <AuditTab order={found} />;
      case "intelligence":
        return <ContextPanel screen="order" recordId={found.id} />;
      default:
        return <OrderInfoTab key={found.id} order={found} patient={person} canChange={canChange} />;
    }
  };

  return (
    <LoadState loading={order.isPending} error={order.error} onRetry={() => void order.refetch()}>
      {order.data ? (
        <div>
          <OrderHeader order={order.data} patient={patient.data} />
          {order.data.approval === "pending" ? (
            <div className="cc-alert po-order-alerts" data-tone="warning" role="status">
              This order waits for approval.
            </div>
          ) : null}
          <div className="po-order">
            <nav className="po-order-tabs" data-folded={folded} aria-label="Order tabs">
              <button type="button" className="po-order-fold" title={folded ? "Expand" : "Collapse"} aria-label={folded ? "Expand tabs" : "Collapse tabs"} onClick={() => setFolded(!folded)}>
                {folded ? <ChevronsRight size={16} aria-hidden /> : <ChevronsLeft size={16} aria-hidden />}
              </button>
              <div role="tablist" aria-orientation="vertical" aria-label="Order">
                {shown.map((tab) => {
                  const Icon = tab.icon;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      className="po-order-tab"
                      aria-selected={tab.id === current.id}
                      title={tab.label}
                      onClick={() =>
                        setParams(
                          (before) => {
                            const next = new URLSearchParams(before);
                            next.set("tab", tab.id);
                            return next;
                          },
                          { replace: true },
                        )
                      }
                    >
                      <Icon size={16} aria-hidden />
                      {folded ? <span className="cc-sr-only" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", clip: "rect(0 0 0 0)" }}>{tab.label}</span> : <span>{tab.label}</span>}
                    </button>
                  );
                })}
              </div>
            </nav>
            <div className="po-order-body" role="tabpanel" aria-label={current.label}>
              {body()}
            </div>
          </div>
        </div>
      ) : null}
    </LoadState>
  );
}
