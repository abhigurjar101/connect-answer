import { listBillingPayerFormsApiV1TenantsTenantIdBillingPayerFormsGet } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { savePayer, type Payer, type PayerInput } from "../../../../features/coverage/api";
import { DataGrid, Dialog, LoadState, StatusChip, TextArea, useClassicAccess, type GridColumn } from "../../../components";
import "../admin.css";
import { activeLabel, ADMIN_BASE, GridButtons, useAdminAction, useTenantId } from "../shared";
import { usePayers, useSchedules } from "./common";

export const PROVIDER_BASE = `${ADMIN_BASE}/insuranceProvider`;

/** The clearing house's payer id claims for this payer go to (the old "Billing Payer"). */
export function billingPayerOf(payer: Payer): string {
  return payer.route_ids?.claims ?? "";
}

/** The fields a payer is saved with, from the payer as read. Its details are left out: a
 *  save without them keeps the stored ones. */
export function payerInput(payer: Payer): PayerInput {
  return {
    name: payer.name,
    aliases: payer.aliases,
    route: payer.route,
    medicare: payer.medicare,
    phone: payer.phone,
    fax: payer.fax,
    claims_address: payer.claims_address,
    website: payer.website,
    notes: payer.notes,
    auth_fax: payer.auth_fax,
    appeal_days: payer.appeal_days,
    states: payer.states ?? [],
    member_prefixes: payer.member_prefixes ?? [],
    branch_ids: payer.branch_ids ?? [],
    route_ids: payer.route_ids ?? {},
    eligibility_identity: payer.eligibility_identity ?? {},
    member_id_formats: payer.member_id_formats ?? [],
  };
}

export function usePayerForms(tenantId: string) {
  return useQuery({
    queryKey: ["classic", "admin", "payer-forms", tenantId],
    queryFn: () => listBillingPayerFormsApiV1TenantsTenantIdBillingPayerFormsGet(tenantId).then((found) => found.forms),
  });
}

/**
 * The old Insurance Provider list: every payer the organization bills, with its status,
 * fee schedule, billing payer and claim form. A row opens the provider's tabs; the Notes
 * cell opens the provider's notes.
 */
export function InsuranceProviderListPage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const payers = usePayers(tenantId);
  const schedules = useSchedules(tenantId);
  const forms = usePayerForms(tenantId);
  const [notes, setNotes] = useState<Payer | null>(null);

  const scheduleOf = (payer: Payer) =>
    (schedules.data ?? [])
      .filter((schedule) => schedule.payer_id === payer.payer_id && schedule.active)
      .map((schedule) => schedule.name)
      .join(", ");
  const formOf = (payer: Payer) => forms.data?.find((form) => form.payer_id === payer.payer_id)?.form_label ?? "";

  const columns: GridColumn<Payer>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 100,
    },
    { id: "name", header: "Provider Name" },
    { id: "payer_id", header: "Provider Code" },
    { id: "legacy", header: "legacyId", value: (row) => row.source_payer_id ?? "", hidden: true },
    { id: "schedule", header: "Fee Schedule", value: scheduleOf },
    { id: "number", header: "Provider #", value: (row) => row.details?.provider_number ?? "" },
    { id: "group", header: "Group", value: (row) => row.details?.group ?? "" },
    { id: "route", header: "Billing Payer", value: billingPayerOf },
    { id: "claims_address", header: "Address" },
    { id: "city", header: "City", value: () => "" },
    { id: "state", header: "State", value: (row) => (row.states ?? []).join(", ") },
    { id: "zip", header: "Zip", value: () => "" },
    { id: "classification", header: "Insurance Additional Classification", value: (row) => (row.medicare ? "Medicare" : ""), hidden: true },
    { id: "form", header: "Claim Form Type", value: formOf },
    { id: "submission", header: "Submission Type", value: (row) => row.details?.submission ?? "", hidden: true },
    { id: "end", header: "End Date", value: () => "", hidden: true },
    { id: "website", header: "Website" },
    {
      id: "notes",
      header: "Notes",
      cell: (row) =>
        row.notes ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={(event) => {
              event.stopPropagation();
              setNotes(row);
            }}
          >
            {row.notes.length > 40 ? `${row.notes.slice(0, 40)}...` : row.notes}
          </button>
        ) : (
          ""
        ),
    },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={payers.isPending} error={payers.error} onRetry={() => void payers.refetch()}>
        <DataGrid
          label="Insurance Provider"
          columns={columns}
          rows={payers.data ?? []}
          rowKey={(row) => row.payer_id}
          onRowClick={(row) => navigate(`${PROVIDER_BASE}/${encodeURIComponent(row.payer_id)}`)}
          storageKey="admin.insuranceProvider"
          exportName="insurance-provider"
          toolbar={
            access.canWrite("coverage.change") ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => navigate(`${PROVIDER_BASE}/new`)}>
                  Add Insurance Provider
                </button>
              </GridButtons>
            ) : null
          }
        />
      </LoadState>
      {notes ? <NotesDialog payer={notes} onClose={() => setNotes(null)} /> : null}
    </div>
  );
}

/** The old "Notes" pop-up of the list: the provider's notes, editable. */
function NotesDialog({ payer, onClose }: { payer: Payer; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [text, setText] = useState(payer.notes);
  return (
    <Dialog
      title="Notes"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn"
            disabled={busy}
            onClick={() =>
              void run(() => savePayer(tenantId, payer.payer_id, { ...payerInput(payer), notes: text }), "Notes saved successfully.", {
                refresh: [["classic", "admin", "payers", tenantId]],
                after: onClose,
              })
            }
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <TextArea label={payer.name} rows={6} maxLength={2000} value={text} onChange={(event) => setText(event.target.value)} />
    </Dialog>
  );
}
