import { useMemo } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { LoadState, Tabs, useClassicAccess, useClassicHeader } from "../../../components";
import { RecordNotes } from "../shared/RecordNotes";
import { firstLast } from "../shared/format";
import "../shared/po.css";
import { newOrderPath, useContact, USER } from "./common";
import { PatientHeader } from "./PatientHeader";
import "./patients.css";
import { AuditTab } from "./tabs/AuditTab";
import { BillingTab } from "./tabs/BillingTab";
import { CampaignsTab } from "./tabs/CampaignsTab";
import { ComplianceTab } from "./tabs/ComplianceTab";
import { DocumentsTab } from "./tabs/DocumentsTab";
import { EquipmentsTab } from "./tabs/EquipmentsTab";
import { InsuranceTab } from "./tabs/InsuranceTab";
import { OrdersTab } from "./tabs/OrdersTab";
import { PatientInfoTab } from "./tabs/PatientInfoTab";
import { PaymentReceiptsTab } from "./tabs/PaymentReceiptsTab";

/**
 * The old Patient Management page: the patient header, then the tabs in the old order
 * (Patient Information, Insurance Information, Order, Notes, Documents, Equipments,
 * Campaigns, Compliance, Billing, Payment Receipt, Audit). The open tab is kept in the
 * address (`?tab=`), as the old tab links were routes.
 */

export const TAB_IDS = ["patientInfo", "insuranceInfo", "order", "note", "document", "equipments", "resupply", "compliance", "billing", "paymentReceipts", "audit"] as const;

export function PatientManagementPage() {
  const { contactId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const contact = useContact(contactId);
  const tab = params.get("tab") ?? "patientInfo";

  const header = useMemo(
    () => ({
      title: contact.data ? `Patient Management - ${firstLast(contact.data)}` : "Patient Management",
      actions: (
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(`${USER}/patientSearch`)}>
            Patient Search
          </button>
          {contact.data?.active && access.canWrite("orders.change") ? (
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(newOrderPath(contactId))}>
              Add Order
            </button>
          ) : null}
        </>
      ),
    }),
    [contact.data, access, navigate, contactId],
  );
  useClassicHeader(header);

  return (
    <LoadState loading={contact.isPending} error={contact.error} onRetry={() => void contact.refetch()}>
      {contact.data ? (
        <div>
          <PatientHeader contact={contact.data} />
          <Tabs
            label="Patient"
            value={tab}
            onChange={(id) => setParams({ tab: id }, { replace: true })}
            items={[
              { id: "patientInfo", label: "Patient Information", content: <PatientInfoTab key={contact.data.updated_at} contact={contact.data} /> },
              { id: "insuranceInfo", label: "Insurance Information", content: <InsuranceTab contact={contact.data} />, hidden: !access.can("coverage.see") },
              { id: "order", label: "Order", content: <OrdersTab contact={contact.data} />, hidden: !access.can("orders.see") },
              {
                id: "note",
                label: "Notes",
                content: <RecordNotes records={[{ type: "contact", id: contact.data.id, tag: "Patient Note" }]} />,
                hidden: !access.can("workqueue.see"),
              },
              { id: "document", label: "Documents", content: <DocumentsTab contact={contact.data} />, hidden: !access.can("documents.see") },
              { id: "equipments", label: "Equipments", content: <EquipmentsTab contact={contact.data} />, hidden: !access.can("orders.see") },
              { id: "resupply", label: "Campaigns", content: <CampaignsTab contact={contact.data} />, hidden: !access.can("resupply.see") },
              { id: "compliance", label: "Compliance", content: <ComplianceTab contact={contact.data} />, hidden: !access.can("compliance.see") },
              { id: "billing", label: "Billing", content: <BillingTab contact={contact.data} />, hidden: !access.can("billing.see") },
              { id: "paymentReceipts", label: "Payment Receipt", content: <PaymentReceiptsTab contact={contact.data} />, hidden: !access.can("billing.see") },
              { id: "audit", label: "Audit", content: <AuditTab contact={contact.data} /> },
            ]}
          />
        </div>
      ) : null}
    </LoadState>
  );
}
