import type { ReactNode } from "react";
import { Link } from "react-router";

import type { Contact } from "../../../../features/contacts/api";
import { APPROVAL_LABEL, MADE_FROM_LABEL, PURPOSE_LABEL, type Order } from "../../../../features/orders/api";
import { OrderHeaderCard, PatientHeaderCard } from "../../../components";
import { mdy, phone } from "../shared/format";
import { useBranches, usePeople } from "../shared/lookups";
import { ORDER_PATH, PATIENT_PATH, statusLabel, useOrderLists } from "./data";

/** Label and value pairs in the old "label: value" row. Empty values are left out. */
export function OrderHeaderFacts({ facts }: { facts: [string, ReactNode][] }) {
  return (
    <dl className="po-facts">
      {facts
        .filter(([, value]) => value !== "" && value !== null && value !== undefined)
        .map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
    </dl>
  );
}

/**
 * The top of the old order page: the patient header (dashboard-patient-header) and the
 * order information header (Order Number, Order Type, STAT, Rx/CMN, Approval Status).
 */
export function OrderHeader({ order, patient }: { order: Order; patient: Contact | undefined }) {
  const lists = useOrderLists();
  const branches = useBranches();
  const people = usePeople();
  const name = patient ? `${patient.last_name}, ${patient.first_name}` : "";
  return (
    <>
      {patient ? (
        <PatientHeaderCard
          name={name}
          dateOfBirth={mdy(patient.dob)}
          caId={patient.label || undefined}
          homePhone={phone(patient.phone)}
          mobile={phone(patient.mobile)}
          email={patient.email}
          alert={patient.do_not_contact ? "Do not contact" : undefined}
          actions={
            <Link className="cc-btn cc-btn-stroked" to={`${PATIENT_PATH}/${patient.id}`}>
              Patient
            </Link>
          }
        />
      ) : null}
      <OrderHeaderCard
        number={order.number}
        status={order.status}
        statusLabel={statusLabel(order.status)}
        patient={name}
        type={lists.labelOf("order_type", order.order_type)}
        dateNeeded={mdy(order.needed_date)}
        owner={people.nameOf(order.assignee_id)}
        orderingDoctor={order.prescriber_name}
        branch={branches.nameOf(order.branch_id)}
        extra={[
          { label: "Approval Status", value: order.approval ? (APPROVAL_LABEL[order.approval] ?? order.approval) : "" },
          { label: "Purpose", value: order.purpose && order.purpose !== "delivery" ? (PURPOSE_LABEL[order.purpose] ?? order.purpose) : "" },
          {
            label: MADE_FROM_LABEL[order.made_from] ?? "Made from",
            value: order.from_order_id ? <Link to={`${ORDER_PATH}/${order.from_order_id}`}>Open</Link> : "",
          },
          { label: "Self Pay", value: order.self_pay ? "Yes" : "" },
        ]}
      />
    </>
  );
}
