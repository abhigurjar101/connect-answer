import { useMutation, useQuery } from "@tanstack/react-query";
import { ShieldCheck, UserPen } from "lucide-react";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchChecks, recordManual, runCheck, STATE, type Check, type ManualBody } from "../../../../features/eligibility/api";
import { chooseInsurance, fetchInsurance, resetInsurance, type Order, type OrderItem } from "../../../../features/orders/api";
import { saveDetails } from "../../../../features/orders/deskApi";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, TextArea, TextField, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime, todayIso, words } from "../shared/format";
import { useOrderDetails, useOrderLists, useRefreshOrder } from "./data";

/**
 * The old "Insurance Verification" tab: the order's insurances by rank (primary, secondary,
 * tertiary) chosen from the patient's policies, each with the electronic and the manual
 * eligibility check; the eligibility checks run for the order; whether staff marked the
 * insurance verified (an order detail); and the order's products with whether each needs
 * prior authorization.
 */

const RANKS = ["Primary", "Secondary", "Tertiary"];

function ManualCheckDialog({ check, onClose }: { check: Check; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [active, setActive] = useState("yes");
  const [checkedOn, setCheckedOn] = useState(todayIso());
  const [how, setHow] = useState<ManualBody["how"]>("phone");
  const [spokeTo, setSpokeTo] = useState("");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => recordManual(tenant.id, check.id, { how, checked_on: checkedOn, active: active === "yes", spoke_to: spokeTo.trim(), reference: reference.trim(), note: note.trim() }),
    onSuccess: () => {
      toast.success("Eligibility saved successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Manual Eligibility Check"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={save.isPending || !checkedOn} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Status"
          required
          options={[
            { value: "yes", label: "Active" },
            { value: "no", label: "Inactive" },
          ]}
          value={active}
          onChange={(event) => setActive(event.target.value)}
        />
        <DateField label="Date Checked" required value={checkedOn} onChange={(event) => setCheckedOn(event.target.value)} />
        <SelectField
          label="Checked By"
          options={[
            { value: "phone", label: "Phone" },
            { value: "portal", label: "Portal" },
            { value: "fax", label: "Fax" },
            { value: "other", label: "Other" },
          ]}
          value={how}
          onChange={(event) => setHow(event.target.value as ManualBody["how"])}
        />
        <TextField label="Spoke To" value={spokeTo} onChange={(event) => setSpokeTo(event.target.value)} />
        <TextField label="Reference #" value={reference} onChange={(event) => setReference(event.target.value)} />
      </FormGrid>
      <TextArea label="Note" rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
    </Dialog>
  );
}

export function InsuranceTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const [chosen, setChosen] = useState<string[]>(["", "", ""]);
  const [manual, setManual] = useState<Check | null>(null);
  const details = useOrderDetails(order.id);
  const keptVerified = details.data?.values.insurance_verified === "Yes";
  const [verified, setVerified] = useState(false);
  useEffect(() => setVerified(keptVerified), [keptVerified]);
  const insurance = useQuery({ queryKey: ["classic", "po", "order-insurance", tenant.id, order.id], retry: false, queryFn: () => fetchInsurance(tenant.id, order.id) });
  const checks = useQuery({ queryKey: ["classic", "po", "order-eligibility", tenant.id, order.id], retry: false, queryFn: () => fetchChecks(tenant.id, { order_id: order.id, limit: 50 }) });
  useEffect(() => {
    if (!insurance.data) return;
    const ranked = [...insurance.data.policies].sort((a, b) => a.rank - b.rank).map((policy) => policy.policy_id);
    setChosen([ranked[0] ?? "", ranked[1] ?? "", ranked[2] ?? ""]);
  }, [insurance.data]);
  const save = useMutation({
    mutationFn: async () => {
      const list: string[] = [];
      for (const id of chosen) {
        if (!id) break;
        list.push(id);
      }
      await chooseInsurance(tenant.id, order.id, list);
      if (verified !== keptVerified) await saveDetails(tenant.id, order.id, { insurance_verified: verified ? "Yes" : "No" });
    },
    onSuccess: () => {
      toast.success("Insurance saved successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const reset = useMutation({
    mutationFn: () => resetInsurance(tenant.id, order.id),
    onSuccess: () => {
      toast.success("Insurance set back to the patient's policies.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const check = useMutation({
    mutationFn: (policyId: string) => runCheck(tenant.id, { order_id: order.id, contact_id: order.contact_id, policy_id: policyId }),
    onSuccess: () => {
      toast.success("Eligibility check sent.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const options = insurance.data?.options ?? [];
  const optionLabel = (id: string) => {
    const found = options.find((option) => option.policy_id === id);
    return found ? `${found.payer_name}${found.plan_name ? ` - ${found.plan_name}` : ""}` : "";
  };
  const latestFor = (policyId: string) => (checks.data?.rows ?? []).find((row) => row.policy_id === policyId);
  const checkColumns: GridColumn<Check>[] = [
    { id: "requested_at", header: "Date Checked", value: (row) => mdyTime(row.requested_at) },
    { id: "policy", header: "Insurance", value: (row) => optionLabel(row.policy_id ?? "") || row.payer_id },
    { id: "state", header: "Status", value: (row) => STATE[row.state] ?? row.state },
    { id: "coverage", header: "Coverage", value: (row) => words(row.coverage) },
    { id: "service_date", header: "Service Date", value: (row) => mdy(row.service_date) },
    { id: "manual", header: "Manual", value: (row) => (row.manual ? "Yes" : "No") },
    { id: "note", header: "Note" },
  ];
  const productColumns: GridColumn<OrderItem>[] = [
    { id: "code", header: "HCPCS" },
    { id: "quantity", header: "Qty", align: "right" },
    { id: "price_type", header: "P/R", value: (item) => lists.labelOf("price_type", item.price_type) },
    { id: "modifiers", header: "Modifiers", value: (item) => item.modifiers.join(", ") },
    { id: "auth", header: "Prior Auth Required", value: (item) => (item.authorization_required == null ? "Not known" : item.authorization_required ? "Yes" : "No") },
  ];
  return (
    <div>
      <section className="po-panel" aria-label="Insurance Verification">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Insurance Verification
        </div>
        <div className="po-panel-body">
          <LoadState loading={insurance.isPending} error={insurance.error} onRetry={() => void insurance.refetch()}>
            {insurance.data?.self_pay ? (
              <div className="cc-alert" data-tone="info">
                This order is self pay.
              </div>
            ) : null}
            {RANKS.map((rank, index) => {
              const id = chosen[index] ?? "";
              const latest = id ? latestFor(id) : undefined;
              return (
                <div key={rank} style={{ display: "flex", alignItems: "flex-end", gap: 8, flexWrap: "wrap" }}>
                  <SelectField
                    label={`${rank} Insurance`}
                    placeholder="None"
                    disabled={!canChange || (index > 0 && !chosen[index - 1])}
                    options={options.map((option) => ({ value: option.policy_id, label: `${option.payer_name}${option.plan_name ? ` - ${option.plan_name}` : ""} (${words(option.level)})` }))}
                    value={id}
                    onChange={(event) => {
                      const next = [...chosen];
                      next[index] = event.target.value;
                      if (!event.target.value) for (let after = index + 1; after < next.length; after += 1) next[after] = "";
                      setChosen(next);
                    }}
                  />
                  {id ? (
                    <>
                      <span>
                        Eligibility: <strong>{latest ? `${STATE[latest.state] ?? latest.state} (${words(latest.coverage)})` : "Not checked"}</strong>
                      </span>
                      <button type="button" className="po-round" title="Electronic Eligibility Check" aria-label={`Electronic Eligibility Check ${rank}`} disabled={!canChange || check.isPending} onClick={() => check.mutate(id)}>
                        <ShieldCheck size={16} aria-hidden />
                      </button>
                      <button
                        type="button"
                        className="po-round"
                        title={latest ? "Manual Eligibility Check" : "Run an electronic check first"}
                        aria-label={`Manual Eligibility Check ${rank}`}
                        disabled={!canChange || !latest}
                        onClick={() => latest && setManual(latest)}
                      >
                        <UserPen size={16} aria-hidden />
                      </button>
                    </>
                  ) : null}
                </div>
              );
            })}
            <Checkbox label="Insurance Verified" checked={verified} disabled={!canChange} onChange={(event) => setVerified(event.target.checked)} />

            {canChange ? (
              <div className="po-actions">
                <button type="button" className="cc-btn cc-btn-stroked" disabled={reset.isPending} onClick={() => reset.mutate()}>
                  Reset
                </button>
                <button type="button" className="cc-btn" disabled={save.isPending} onClick={() => save.mutate()}>
                  Save
                </button>
              </div>
            ) : null}
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Eligibility Checks">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Eligibility Checks
        </div>
        <div className="po-panel-body">
          <DataGrid
            label="Eligibility Checks"
            columns={checkColumns}
            rows={checks.data?.rows ?? []}
            rowKey={(row) => row.id}
            loading={checks.isPending}
            error={checks.error ? messageOf(checks.error) : undefined}
            defaultPageSize={10}
            emptyText="No eligibility checks for this order."
          />
        </div>
      </section>
      <section className="po-panel" aria-label="Order Details">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Order Details
        </div>
        <div className="po-panel-body">
          <DataGrid label="Order Products" columns={productColumns} rows={order.items} rowKey={(item) => item.id} defaultPageSize={10} emptyText="No products." />
        </div>
      </section>
      {manual ? <ManualCheckDialog check={manual} onClose={() => setManual(null)} /> : null}
    </div>
  );
}
