import type { ReactNode } from "react";

import { StatusChip } from "./StatusChip";

/**
 * The header cards the old patient and order screens open with: the name in blue, then
 * label/value pairs in a row. Values left empty are not shown; a value the new API does not
 * give yet can be passed as `<ComingSoon />`.
 */

export interface HeaderFact {
  label: string;
  value: ReactNode;
}

function Facts({ facts }: { facts: HeaderFact[] }) {
  const shown = facts.filter((fact) => fact.value !== "" && fact.value !== null && fact.value !== undefined);
  return (
    <dl>
      {shown.map((fact) => (
        <div key={fact.label}>
          <dt>{fact.label}:</dt>
          <dd>{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function PatientHeaderCard({
  name,
  dateOfBirth,
  caId,
  homePhone,
  mobile,
  email,
  branch,
  alert,
  extra = [],
  actions,
}: {
  name: string;
  dateOfBirth?: string;
  /** The patient's id shown as "CA ID" in the old app; use the record's number. */
  caId?: string;
  homePhone?: string;
  mobile?: string;
  email?: string;
  branch?: string;
  alert?: ReactNode;
  extra?: HeaderFact[];
  actions?: ReactNode;
}) {
  return (
    <section className="cc-headcard" aria-label={`Patient ${name}`}>
      <span className="cc-headcard-name">{name}</span>
      <Facts
        facts={[
          { label: "DOB", value: dateOfBirth },
          { label: "CA ID", value: caId },
          { label: "Home Phone", value: homePhone },
          { label: "Mobile", value: mobile },
          { label: "Email", value: email },
          { label: "Branch", value: branch },
          { label: "Alert", value: alert },
          ...extra,
        ]}
      />
      {actions ? <span style={{ marginLeft: "auto" }}>{actions}</span> : null}
    </section>
  );
}

export function OrderHeaderCard({
  number,
  status,
  statusLabel,
  patient,
  type,
  dateNeeded,
  owner,
  orderingDoctor,
  branch,
  extra = [],
  actions,
}: {
  number: string;
  status?: string;
  statusLabel?: string;
  patient?: string;
  type?: string;
  dateNeeded?: string;
  owner?: string;
  orderingDoctor?: string;
  branch?: string;
  extra?: HeaderFact[];
  actions?: ReactNode;
}) {
  return (
    <section className="cc-headcard" aria-label={`Order ${number}`}>
      <span className="cc-headcard-name">Order #{number}</span>
      {status ? <StatusChip status={status} label={statusLabel} /> : null}
      <Facts
        facts={[
          { label: "Patient", value: patient },
          { label: "Type", value: type },
          { label: "Date Needed", value: dateNeeded },
          { label: "Order Owner", value: owner },
          { label: "Ordering Doctor", value: orderingDoctor },
          { label: "Branch Office", value: branch },
          ...extra,
        ]}
      />
      {actions ? <span style={{ marginLeft: "auto" }}>{actions}</span> : null}
    </section>
  );
}
