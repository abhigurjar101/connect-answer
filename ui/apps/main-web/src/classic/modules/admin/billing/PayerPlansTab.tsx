import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { Payer } from "../../../../features/coverage/api";
import { addPayerPlan, blankPlan, changePayerPlan, fetchPayerPlans, PLAN_KIND_LABEL, planInput, type PayerPlan, type PlanInput, type PlanKind } from "../../../../features/coverage/plansApi";
import { Card, DataGrid, Dialog, FormGrid, SelectField, TextArea, TextField, useClassicAccess, type GridColumn } from "../../../components";
import { useAdminAction, useTenantId } from "../shared";

/** The provider's plans and employer groups (t_0095), on their own tab. The payer record
 *  itself is unchanged; a plan or group is switched off, never deleted. */
export function PayerPlansTab({ payer }: { payer: Payer }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const canWrite = access.canWrite("coverage.change");
  const { run, busy } = useAdminAction();
  const key = ["classic", "admin", "payer-plans", tenantId, payer.payer_id];
  const plans = useQuery({ queryKey: key, queryFn: () => fetchPayerPlans(tenantId, payer.payer_id) });
  const [editing, setEditing] = useState<{ kind: PlanKind; plan: PayerPlan | null } | null>(null);
  const all = plans.data ?? [];
  const planName = (id: string | null) => {
    const found = all.find((item) => item.id === id);
    return found ? found.name || found.code : "";
  };
  const toggle = (row: PayerPlan) => run(() => changePayerPlan(tenantId, row.id, { ...planInput(row), active: !row.active }), row.active ? "Switched off successfully." : "Switched on successfully.", { refresh: [key] });
  const commands = (row: PayerPlan) =>
    canWrite ? (
      <>
        <button type="button" className="ca-admin-link" onClick={() => setEditing({ kind: row.kind as PlanKind, plan: row })}>
          Edit
        </button>{" "}
        <button type="button" className="ca-admin-link" disabled={busy} onClick={() => void toggle(row)}>
          {row.active ? "Switch Off" : "Switch On"}
        </button>
      </>
    ) : null;
  const status: GridColumn<PayerPlan> = { id: "active", header: "Status", value: (row) => (row.active ? "Active" : "Switched off") };
  const planColumns: GridColumn<PayerPlan>[] = [
    { id: "code", header: "Plan Number", value: (row) => row.code },
    { id: "name", header: "Plan Name", value: (row) => row.name },
    { id: "type", header: "Plan Type", value: (row) => row.plan_type },
    { id: "admin", header: "Administrator", value: (row) => row.administrator },
    { id: "network", header: "Network", value: (row) => row.network },
    status,
    { id: "edit", header: "", sortable: false, filter: false, cell: commands },
  ];
  const groupColumns: GridColumn<PayerPlan>[] = [
    { id: "code", header: "Group Number", value: (row) => row.code },
    { id: "name", header: "Group Name", value: (row) => row.name },
    { id: "employer", header: "Employer", value: (row) => row.employer },
    { id: "plan", header: "Plan", value: (row) => planName(row.plan_id) },
    { id: "network", header: "Network", value: (row) => row.network },
    status,
    { id: "edit", header: "", sortable: false, filter: false, cell: commands },
  ];
  return (
    <>
      {(["plan", "group"] as const).map((kind) => (
        <Card
          key={kind}
          title={kind === "plan" ? "Plans" : "Employer Groups"}
          actions={
            canWrite ? (
              <button type="button" className="cc-btn" onClick={() => setEditing({ kind, plan: null })}>
                {kind === "plan" ? "Add Plan" : "Add Group"}
              </button>
            ) : null
          }
        >
          <DataGrid
            label={kind === "plan" ? "Plans" : "Employer Groups"}
            columns={kind === "plan" ? planColumns : groupColumns}
            rows={all.filter((item) => item.kind === kind)}
            rowKey={(row) => row.id}
            loading={plans.isPending}
            error={plans.error ? plans.error.message : undefined}
            emptyText={kind === "plan" ? "No plans for this provider" : "No employer groups for this provider"}
          />
        </Card>
      ))}
      {editing ? (
        <PlanDialog
          key={editing.plan?.id ?? `new-${editing.kind}`}
          kind={editing.kind}
          plan={editing.plan}
          planOptions={all.filter((item) => item.kind === "plan" && item.active).map((item) => ({ value: item.id, label: item.name ? `${item.name} (${item.code})` : item.code }))}
          busy={busy}
          onClose={() => setEditing(null)}
          onSave={(input) =>
            void run(
              () => (editing.plan ? changePayerPlan(tenantId, editing.plan.id, input) : addPayerPlan(tenantId, payer.payer_id, editing.kind, input)),
              `${PLAN_KIND_LABEL[editing.kind]} saved successfully.`,
              { refresh: [key], after: () => setEditing(null) },
            )
          }
        />
      ) : null}
    </>
  );
}

function PlanDialog({
  kind,
  plan,
  planOptions,
  busy,
  onSave,
  onClose,
}: {
  kind: PlanKind;
  plan: PayerPlan | null;
  planOptions: { value: string; label: string }[];
  busy: boolean;
  onSave: (input: PlanInput) => void;
  onClose: () => void;
}) {
  const [form, setForm] = useState<PlanInput>(plan ? planInput(plan) : blankPlan);
  const [error, setError] = useState<string>();
  const set = (patch: Partial<PlanInput>) => setForm({ ...form, ...patch });
  const save = () => {
    if (!form.code.trim()) return setError(kind === "plan" ? "Plan Number is Required" : "Group Number is Required");
    setError(undefined);
    onSave({ ...form, code: form.code.trim() });
  };
  return (
    <Dialog
      title={kind === "plan" ? "Plan" : "Employer Group"}
      onClose={onClose}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={save}>
            {plan ? "Update" : "Save"}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label={kind === "plan" ? "Plan Number" : "Group Number"} required maxLength={45} value={form.code} error={error} onChange={(event) => set({ code: event.target.value })} />
        <TextField label="Name" maxLength={200} value={form.name ?? ""} onChange={(event) => set({ name: event.target.value })} />
        {kind === "plan" ? (
          <>
            <TextField label="Plan Type" maxLength={200} value={form.plan_type ?? ""} onChange={(event) => set({ plan_type: event.target.value })} />
            <TextField label="Administrator" maxLength={200} value={form.administrator ?? ""} onChange={(event) => set({ administrator: event.target.value })} />
          </>
        ) : (
          <>
            <TextField label="Employer" maxLength={200} value={form.employer ?? ""} onChange={(event) => set({ employer: event.target.value })} />
            <SelectField label="Plan" placeholder="Not known" options={planOptions} value={form.plan_id ?? ""} onChange={(event) => set({ plan_id: event.target.value || null })} />
          </>
        )}
        <TextField label="Network" maxLength={200} value={form.network ?? ""} onChange={(event) => set({ network: event.target.value })} />
      </FormGrid>
      <TextArea label="Notes" maxLength={1000} value={form.notes ?? ""} onChange={(event) => set({ notes: event.target.value })} />
    </Dialog>
  );
}
