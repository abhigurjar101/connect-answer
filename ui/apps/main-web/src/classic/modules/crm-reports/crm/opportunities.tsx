import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  fetchOpportunityDetails,
  noOpportunityDetails,
  saveOpportunityDetails,
  type OpportunityDetails,
} from "../../../../features/crm/detailsApi";
import {
  addOpportunity,
  APPROVAL,
  BUSINESS_TYPE,
  decideOpportunity,
  fetchOpportunities,
  fetchStages,
  LEAD_SOURCE,
  moveOpportunity,
  noOpportunity,
  opportunityInput,
  saveOpportunity,
  submitOpportunity,
  type Opportunity,
  type OpportunityInput,
  type OpportunitySearch,
  type Stage,
} from "../../../../features/crm/opportunityApi";
import { messageOf } from "../../../../lib/api";
import {
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import {
  CRM,
  dateText,
  listChoices,
  useAllAccounts,
  useLists,
  useMembers,
} from "../shared";

/** Opportunities: the old grid (bucket, Approval Pending and a referral source's tab) and
 *  the old Add / Edit Opportunity form, over the `crm` module's opportunities and their
 *  details. */

const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));

/** "A, B; C" as a list. */
export const listOf = (text: string) =>
  text
    .split(/[;,]/)
    .map((part) => part.trim())
    .filter(Boolean);

export function useStages() {
  const { tenant } = useWorkspace();
  const stages = useQuery({
    queryKey: ["classic", "crm-reports", "opportunity-stages", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchStages(tenant.id).catch(() => [] as Stage[]),
  });
  return stages.data ?? [];
}

/** A short status for the grid: the approval while it is asked for or decided, else the
 *  stage. */
function statusOf(row: Opportunity, stages: Stage[]): string {
  if (row.approval !== "none") return APPROVAL[row.approval];
  return stages.find((stage) => stage.key === row.stage)?.label ?? row.stage;
}

function DecideDialog({
  opportunity,
  approve,
  onClose,
}: {
  opportunity: Opportunity;
  approve: boolean;
  onClose: () => void;
}) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const decide = async () => {
    if (!approve && !reason.trim()) {
      setError("Reason is required.");
      return;
    }
    setBusy(true);
    try {
      await decideOpportunity(tenant.id, opportunity.id, approve, reason.trim());
      await client.invalidateQueries({ queryKey: ["classic", "crm-reports"] });
      toast.success(approve ? "Opportunity approved." : "Opportunity rejected.");
      onClose();
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={approve ? "Approve Opportunity" : "Reject Opportunity"}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={busy}
            onClick={() => void decide()}
          >
            {approve ? "Approve" : "Reject"}
          </button>
        </>
      }
    >
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
      <p>{opportunity.name}</p>
      <TextArea
        label="Reason"
        required={!approve}
        rows={2}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
      />
    </Dialog>
  );
}

/** The old opportunity grid. `approval` "decided" shows approved and rejected ones. */
export function OpportunityGrid({
  label,
  completed,
  accountId,
  approval,
}: {
  label: string;
  completed?: boolean;
  accountId?: string;
  approval?: "pending" | "decided";
}) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const members = useMembers();
  const accounts = useAllAccounts();
  const stages = useStages();
  const access = useClassicAccess();
  const [deciding, setDeciding] = useState<{ row: Opportunity; approve: boolean } | null>(
    null,
  );
  const search: OpportunitySearch = {
    ...(accountId ? { account_id: accountId } : {}),
    ...(approval === "pending" ? { approval: "pending" } : {}),
    limit: 200,
  };
  const found = useQuery({
    queryKey: ["classic", "crm-reports", "opportunities", tenant.id, accountId ?? "", approval ?? ""],
    retry: false,
    queryFn: () => fetchOpportunities(tenant.id, search),
  });
  const rows = (found.data?.rows ?? []).filter(
    (row) =>
      approval !== "decided" || row.approval === "approved" || row.approval === "rejected",
  );
  const byId = new Map((accounts.data?.rows ?? []).map((account) => [account.id, account]));
  const canApprove = access.canWrite("crm.opportunities.approve");
  const columns: GridColumn<Opportunity>[] = [
    { id: "name", header: "Opportunity" },
    {
      id: "doctor",
      header: "Doctor Name",
      value: (row) =>
        byId.get(row.account_id)?.directory_kind === "person" ? byId.get(row.account_id)!.name : "",
    },
    {
      id: "facility",
      header: "Facility Name",
      value: (row) =>
        byId.get(row.account_id)?.directory_kind === "place" ? byId.get(row.account_id)!.name : "",
    },
    {
      id: "lead_type",
      header: "Lead Type",
      value: (row) => BUSINESS_TYPE[row.business_type] ?? row.business_type,
    },
    { id: "rep", header: "Primary Marketing Rep", value: (row) => members.name(row.owner_user_id) },
    {
      id: "created",
      header: "Created On",
      value: (row) => row.created_at,
      cell: (row) => dateText(row.created_at),
      width: 110,
    },
    {
      id: "status",
      header: "Status",
      value: (row) => statusOf(row, stages),
      cell: (row) => (
        <StatusChip status={row.approval !== "none" ? row.approval : row.stage} label={statusOf(row, stages)} />
      ),
    },
    { id: "created_by", header: "Created By", value: (row) => members.name(row.created_by) },
    ...(completed
      ? [
          {
            id: "status_by",
            header: "Status Change By",
            value: (row: Opportunity) => members.name(row.decided_by),
          },
        ]
      : []),
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      cell: (row) => (
        <span>
          <button
            type="button"
            className="cr-link"
            onClick={() => void navigate(`${CRM}/opportunity/${row.id}`)}
          >
            {row.closed_at ? "View" : "Edit"}
          </button>
          {approval === "pending" && canApprove ? (
            <>
              {" "}
              <button
                type="button"
                className="cr-link"
                onClick={() => setDeciding({ row, approve: true })}
              >
                Approve
              </button>{" "}
              <button
                type="button"
                className="cr-link"
                onClick={() => setDeciding({ row, approve: false })}
              >
                Reject
              </button>
            </>
          ) : null}
        </span>
      ),
    },
  ];
  return (
    <>
      <DataGrid
        label={label}
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        loading={found.isPending}
        error={found.error ? messageOf(found.error) : undefined}
        emptyText="No opportunities."
        exportName={label.replace(/\s+/g, "-").toLowerCase()}
      />
      {deciding ? (
        <DecideDialog
          opportunity={deciding.row}
          approve={deciding.approve}
          onClose={() => setDeciding(null)}
        />
      ) : null}
    </>
  );
}

/** The facility types from the directory's list, for an opportunity's Facility Type. */
function useFacilityTypes() {
  return listChoices(useLists(), "facility_type", undefined, "label");
}

export interface OpportunityFormValue {
  input: OpportunityInput;
  stage: string;
  details: OpportunityDetails;
  products: string;
  competitors: string;
  reason: string;
}

/** The old Opportunity, Target Product and Competition panels; the caller adds the
 *  referral source fields above. */
export function OpportunityFields({
  value,
  onChange,
  existing,
  disabled,
  errors,
}: {
  value: OpportunityFormValue;
  onChange: (next: OpportunityFormValue) => void;
  existing?: Opportunity;
  disabled: boolean;
  errors: Record<string, string>;
}) {
  const members = useMembers();
  const stages = useStages();
  const facilityTypes = useFacilityTypes();
  const input = (key: keyof OpportunityInput) => (event: { target: { value: string } }) =>
    onChange({ ...value, input: { ...value.input, [key]: event.target.value } });
  const detail = (key: keyof OpportunityDetails) => (event: { target: { value: string } }) =>
    onChange({ ...value, details: { ...value.details, [key]: event.target.value } });
  const stageChoices = stages
    .filter((stage) => existing || stage.outcome === "open")
    .map((stage) => ({ value: stage.key, label: stage.label }));
  const current = stages.find((stage) => stage.key === existing?.stage);
  const target = stages.find((stage) => stage.key === value.stage);
  const needsReason = Boolean(
    existing &&
      value.stage !== existing.stage &&
      (target?.outcome === "lost" || (current && current.outcome !== "open")),
  );
  return (
    <>
      <FormGrid>
        <TextField
          label="Opportunity"
          required
          disabled={disabled}
          value={value.input.name}
          onChange={input("name")}
          error={errors.name}
        />
        <SelectField
          label="Lead Source"
          required
          disabled={disabled}
          options={options(LEAD_SOURCE)}
          value={value.input.lead_source}
          onChange={input("lead_source")}
        />
        <SelectField
          label="Sales Stage"
          required
          placeholder={existing ? undefined : "Select"}
          disabled={disabled && !existing?.closed_at}
          options={stageChoices}
          value={value.stage}
          onChange={(event) => onChange({ ...value, stage: event.target.value })}
        />
        {needsReason ? (
          <TextArea
            label="Reason"
            required
            rows={1}
            value={value.reason}
            onChange={(event) => onChange({ ...value, reason: event.target.value })}
            error={errors.reason}
          />
        ) : null}
        {facilityTypes.length ? (
          <SelectField
            label="Facility Type"
            placeholder="Select"
            disabled={disabled}
            options={
              value.details.facility_type &&
              !facilityTypes.some((option) => option.value === value.details.facility_type)
                ? [...facilityTypes, { value: value.details.facility_type, label: value.details.facility_type }]
                : facilityTypes
            }
            value={value.details.facility_type}
            onChange={detail("facility_type")}
          />
        ) : (
          <TextField
            label="Facility Type"
            disabled={disabled}
            value={value.details.facility_type}
            onChange={detail("facility_type")}
          />
        )}
        <TextArea
          label="Description"
          rows={1}
          disabled={disabled}
          value={value.details.description}
          onChange={detail("description")}
        />
      </FormGrid>
      <hr className="cr-divider" />
      <FormGrid>
        <SelectField
          label="Lead Type"
          required
          disabled={disabled}
          options={options(BUSINESS_TYPE)}
          value={value.input.business_type}
          onChange={input("business_type")}
        />
        <TextField
          label="Next Step"
          disabled={disabled}
          value={value.input.next_step}
          onChange={input("next_step")}
        />
        <DateField
          label="Expected Close Date"
          disabled={disabled}
          value={value.input.expected_close ?? ""}
          onChange={(event) =>
            onChange({
              ...value,
              input: { ...value.input, expected_close: event.target.value || null },
            })
          }
        />
        <TextField
          label="Probability"
          type="number"
          min={0}
          max={100}
          disabled={disabled}
          value={value.input.probability ?? ""}
          onChange={(event) =>
            onChange({
              ...value,
              input: {
                ...value.input,
                probability: event.target.value === "" ? null : Number(event.target.value),
              },
            })
          }
          error={errors.probability}
        />
      </FormGrid>
      <h3 className="cr-section-title">Marketing Information</h3>
      <FormGrid>
        <SelectField
          label="Primary Marketing Rep"
          required
          placeholder="Select"
          disabled={disabled}
          options={members.options}
          value={value.input.owner_user_id ?? ""}
          onChange={(event) =>
            onChange({
              ...value,
              input: { ...value.input, owner_user_id: event.target.value || null },
            })
          }
        />
      </FormGrid>
      <h3 className="cr-section-title">Target Product</h3>
      <FormGrid>
        <TextField
          label="Products"
          hint="Item codes or names, separated by commas."
          disabled={disabled}
          value={value.products}
          onChange={(event) => onChange({ ...value, products: event.target.value })}
        />
        <TextField
          label="Monthly Goal"
          type="number"
          min={0}
          disabled={disabled}
          value={value.details.monthly_goal || ""}
          onChange={detail("monthly_goal")}
          error={errors.monthly_goal}
        />
        <TextField
          label="Total Monthly Opportunity"
          type="number"
          min={0}
          disabled={disabled}
          value={value.details.monthly_opportunity || ""}
          onChange={detail("monthly_opportunity")}
          error={errors.monthly_opportunity}
        />
      </FormGrid>
      <h3 className="cr-section-title">Competition</h3>
      <FormGrid>
        <TextField
          label="Competitor Name"
          hint="Separate names with commas."
          disabled={disabled}
          value={value.competitors}
          onChange={(event) => onChange({ ...value, competitors: event.target.value })}
        />
        <TextField
          label="Locations"
          disabled={disabled}
          value={value.details.locations}
          onChange={detail("locations")}
        />
        <TextArea
          label="Notes by location"
          rows={1}
          disabled={disabled}
          value={value.details.location_notes}
          onChange={detail("location_notes")}
        />
      </FormGrid>
    </>
  );
}

const whole = (value: unknown) => {
  const text = String(value ?? "").trim();
  return text === "" ? 0 : Number(text);
};

/** The checks the old form made before saving. */
export function opportunityErrors(value: OpportunityFormValue): Record<string, string> {
  const found: Record<string, string> = {};
  if (!value.input.name.trim()) found.name = "Opportunity is required.";
  const chance = value.input.probability;
  if (chance !== null && (!Number.isInteger(chance) || chance < 0 || chance > 100))
    found.probability = "Probability is a whole number from 0 to 100.";
  for (const key of ["monthly_goal", "monthly_opportunity"] as const) {
    const number = whole(value.details[key]);
    if (!Number.isInteger(number) || number < 0) found[key] = "Enter a whole number.";
  }
  return found;
}

export function formOf(found?: Opportunity, details?: OpportunityDetails): OpportunityFormValue {
  return {
    input: found ? opportunityInput(found) : { ...noOpportunity },
    stage: found?.stage ?? "",
    details: details ?? { ...noOpportunityDetails },
    products: (found?.products ?? []).join(", "),
    competitors: (found?.competitors ?? []).join(", "),
    reason: "",
  };
}

function bodyOf(value: OpportunityFormValue): OpportunityInput {
  return {
    ...value.input,
    name: value.input.name.trim(),
    next_step: value.input.next_step.trim(),
    products: listOf(value.products),
    competitors: listOf(value.competitors),
  };
}

function detailsOf(value: OpportunityFormValue): OpportunityDetails {
  return {
    ...value.details,
    monthly_goal: whole(value.details.monthly_goal),
    monthly_opportunity: whole(value.details.monthly_opportunity),
  };
}

/** Save a new opportunity on the account, then its details. */
export async function addWithDetails(
  tenantId: string,
  accountId: string,
  value: OpportunityFormValue,
): Promise<Opportunity> {
  const added = await addOpportunity(tenantId, accountId, {
    ...bodyOf(value),
    ...(value.stage ? { stage: value.stage } : {}),
  });
  await saveOpportunityDetails(tenantId, added.id, detailsOf(value));
  return added;
}

/** Save an existing opportunity: the stage through a move, then its fields and details. */
export async function saveWithDetails(
  tenantId: string,
  existing: Opportunity,
  value: OpportunityFormValue,
): Promise<void> {
  let current = existing;
  if (value.stage && value.stage !== existing.stage)
    current = await moveOpportunity(tenantId, existing.id, value.stage, value.reason.trim());
  if (current.closed_at) return;
  await saveOpportunity(tenantId, existing.id, bodyOf(value));
  await saveOpportunityDetails(tenantId, existing.id, detailsOf(value));
}

/** An opportunity's details, loaded with it for the edit form. */
export function useOpportunityDetails(id: string) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "crm-reports", "opportunity-details", tenant.id, id],
    enabled: Boolean(id),
    retry: false,
    queryFn: () => fetchOpportunityDetails(tenant.id, id),
  });
}

/** Ask for approval from the edit form. */
export function SubmitButton({ opportunity }: { opportunity: Opportunity }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const [busy, setBusy] = useState(false);
  if (opportunity.closed_at || opportunity.approval === "pending") return null;
  return (
    <button
      type="button"
      className="cc-btn cc-btn-stroked"
      disabled={busy}
      onClick={() => {
        setBusy(true);
        void submitOpportunity(tenant.id, opportunity.id)
          .then(async () => {
            await client.invalidateQueries({ queryKey: ["classic", "crm-reports"] });
            toast.success("Sent for approval.");
          })
          .catch((failure: unknown) => toast.error(messageOf(failure)))
          .finally(() => setBusy(false));
      }}
    >
      Submit for Approval
    </button>
  );
}

/** Keep the form in step with what loaded. */
export function useLoadedForm(found?: Opportunity, details?: OpportunityDetails) {
  const [value, setValue] = useState<OpportunityFormValue>(() => formOf(found, details));
  useEffect(() => {
    if (found && details) setValue(formOf(found, details));
  }, [found, details]);
  return [value, setValue] as const;
}
