import { useQuery, useQueryClient } from "@tanstack/react-query";
import { History } from "lucide-react";
import { createContext, useContext, useMemo } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, type Contact } from "../../../../features/contacts/api";
import { fetchPolicies, type Policy } from "../../../../features/coverage/api";
import { ANSWERABLE, fetchCycle, type CycleRecord } from "../../../../features/resupply/api";
import {
  LoadState,
  PatientHeaderCard,
  useClassicAccess,
  useClassicHeader,
  type ClassicAccess,
} from "../../../components";
import { ContactPatient } from "./ContactPatient";
import { EditDetail } from "./EditDetail";
import { OrderDocuments } from "./OrderDocuments";
import { OrderHistoryDialog } from "./OrderHistoryDialog";
import { OrderNotes } from "./OrderNotes";
import {
  branchName,
  dateText,
  enrolmentPath,
  managementPath,
  patientName,
  phoneText,
  RESUPPLY,
  useBranches,
  usePeople,
  usePrograms,
  workflowText,
} from "./shared";
import "./resupply.css";

/** What the tabs of one resupply order share. */
export interface ManagedOrder {
  cycle: CycleRecord;
  contact: Contact;
  policies: Policy[];
  /** Completed, cancelled or closed: the old screen froze its buttons. */
  frozen: boolean;
  /** Reads the cycle (and its counts) again after a change. */
  refresh: () => Promise<void>;
}

const ManagedContext = createContext<ManagedOrder | null>(null);

export function useManagedOrder(): ManagedOrder {
  const value = useContext(ManagedContext);
  if (!value) throw new Error("useManagedOrder must be used within the resupply patient management page");
  return value;
}

interface TabDef {
  id: string;
  label: string;
  can: (access: ClassicAccess) => boolean;
}

/** The old tabs, in order, with the permission each needed. */
const TABS: TabDef[] = [
  { id: "contactPatient", label: "Contact Patient", can: (access) => access.can("resupply.see") },
  { id: "resupplyNotes", label: "Notes", can: (access) => access.can("workqueue.see") },
  { id: "resupplyDocuments", label: "Documents", can: (access) => access.can("documents.see") },
  { id: "editDetail", label: "Edit Detail", can: (access) => access.can("contacts.see") },
];

/** The primary (else the first in force) policy: the old header's "Insurance(P)". */
export function primaryPolicy(policies: Policy[]): Policy | undefined {
  const live = policies.filter((policy) => policy.active);
  return live.find((policy) => policy.level === "primary") ?? live.find((policy) => policy.in_force) ?? live[0];
}

/**
 * The old Resupply Order Management screen of one resupply order (`resupplyPtientManagement/
 * :patientId/:resupplyOrderId/...`): the patient header with Order History, then the
 * Contact Patient, Notes, Documents and Edit Detail tabs. The order is the new API's cycle.
 */
export function PatientManagement() {
  const { contactId = "", cycleId = "" } = useParams();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const access = useClassicAccess();
  const programs = usePrograms();
  const branches = useBranches();
  const people = usePeople();

  const rest = pathname.split(`/${cycleId}`)[1] ?? "";
  const [tab = "", sub = ""] = rest.split("/").filter(Boolean);
  const historyOpen = tab === "orderHistory";

  const cycle = useQuery({
    queryKey: ["classic", "resupply", "cycle", tenant.id, cycleId],
    retry: false,
    queryFn: () => fetchCycle(tenant.id, cycleId),
  });
  const contact = useQuery({
    queryKey: ["classic", "resupply", "contact", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchContact(tenant.id, contactId),
  });
  const policies = useQuery({
    queryKey: ["classic", "resupply", "policies", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: contactId }).then((page) => page.rows).catch(() => [] as Policy[]),
  });

  const header = useMemo(
    () => ({
      title: "Resupply Order Management",
      actions: (
        <Link className="cc-btn cc-btn-stroked" to={`${RESUPPLY}/resupplyPtientManagement?contact=${contactId}`}>
          Back To Bucket
        </Link>
      ),
    }),
    [contactId],
  );
  useClassicHeader(header);

  const shown = TABS.filter((item) => item.can(access));
  if (!tab) return <Navigate to={managementPath(contactId, cycleId)} replace />;

  const found = cycle.data;
  const person = contact.data;
  const value: ManagedOrder | null =
    found && person
      ? {
          cycle: found,
          contact: person,
          policies: policies.data ?? [],
          frozen: !ANSWERABLE.includes(found.status),
          refresh: () => client.invalidateQueries({ queryKey: ["classic", "resupply"] }),
        }
      : null;
  const policy = primaryPolicy(policies.data ?? []);
  const current = historyOpen ? "contactPatient" : tab;

  return (
    <LoadState loading={cycle.isPending || contact.isPending} error={cycle.error ?? contact.error}>
      {value && found && person ? (
        <ManagedContext.Provider value={value}>
          <PatientHeaderCard
            name={patientName(person)}
            dateOfBirth={dateText(person.dob)}
            caId={person.label || undefined}
            homePhone={phoneText(person.phone)}
            mobile={phoneText(person.mobile)}
            branch={branchName(branches, found.branch_id)}
            extra={[
              { label: "CA / Legacy ID", value: person.label },
              { label: "Insurance(P)", value: policy?.payer_name ?? "" },
              { label: "Ends On", value: dateText(policy?.ends) },
              { label: "Date Needed", value: dateText(found.due_on) },
              { label: "Order Owner", value: people.name(found.owner_id) },
              { label: "Assign To", value: people.name(found.assignee_id) },
              { label: "Workflow Status", value: workflowText(found.status) },
              { label: "Resupply Order Type", value: programs.orderType(found.program_id) || programs.name(found.program_id) },
            ]}
            actions={
              <span style={{ display: "inline-flex", gap: 8 }}>
                <Link className="cc-btn cc-btn-stroked" to={enrolmentPath(found.enrolment_id)}>
                  Enrolment
                </Link>
                <button
                  type="button"
                  className="cc-btn cc-btn-stroked"
                  title="Order History"
                  onClick={() => void navigate(managementPath(contactId, cycleId, "orderHistory"))}
                >
                  <History size={16} aria-hidden /> Order History
                </button>
              </span>
            }
          />
          <nav className="cc-tabs rs-nav-tabs" role="tablist" aria-label="Resupply order">
            {shown.map((item) => (
              <Link
                key={item.id}
                role="tab"
                aria-selected={item.id === current}
                className="cc-tab"
                to={managementPath(contactId, cycleId, item.id)}
              >
                {item.label}
              </Link>
            ))}
          </nav>
          <div className="cc-tab-panel" role="tabpanel">
            {current === "contactPatient" ? <ContactPatient editFlg={sub === "editFlg"} /> : null}
            {current === "resupplyNotes" ? <OrderNotes noteId={sub} /> : null}
            {current === "resupplyDocuments" ? <OrderDocuments /> : null}
            {current === "editDetail" ? <EditDetail editFlg={sub === "editFlg"} /> : null}
          </div>
          {historyOpen ? (
            <OrderHistoryDialog onClose={() => void navigate(managementPath(contactId, cycleId), { replace: true })} />
          ) : null}
        </ManagedContext.Provider>
      ) : null}
    </LoadState>
  );
}
