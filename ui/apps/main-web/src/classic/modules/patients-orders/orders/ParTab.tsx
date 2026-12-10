import type { NewCoverageAuthorizationBodyChannel, NewCoverageAuthorizationBodyKind } from "@connect/api-contracts";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addAuthorization, AUTH_STATUS, fetchAuthorizations, KIND, type Authorization } from "../../../../features/coverage/api";
import { fetchInsurance, type Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, DateField, Dialog, FormGrid, SelectField, TextField, useClassicToast, type GridColumn } from "../../../components";
import { mdy, words } from "../shared/format";
import { PAR_PATH, useRefreshOrder } from "./data";

/**
 * The old insurance-auth (PAR) tab of an order: the prior authorization requests for the
 * order, each opening the PAR page, and "Add PAR" for one of the order's payers with the
 * products that need it.
 */

function AddParDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const navigate = useNavigate();
  const insurance = useQuery({ queryKey: ["classic", "po", "order-insurance", tenant.id, order.id], retry: false, queryFn: () => fetchInsurance(tenant.id, order.id) });
  const [payerId, setPayerId] = useState("");
  const [kind, setKind] = useState<NewCoverageAuthorizationBodyKind>("first");
  const [channel, setChannel] = useState<NewCoverageAuthorizationBodyChannel>("portal");
  const [number, setNumber] = useState("");
  const [reference, setReference] = useState("");
  const [starts, setStarts] = useState("");
  const [ends, setEnds] = useState("");
  const [units, setUnits] = useState("");
  const [codes, setCodes] = useState<string[]>(order.items.filter((item) => item.authorization_required !== false).map((item) => item.code));
  const payers = (insurance.data?.policies ?? []).map((policy) => ({ value: policy.payer_id, label: `${policy.rank_label}: ${policy.payer_name}` }));
  const add = useMutation({
    mutationFn: () =>
      addAuthorization(tenant.id, {
        order_id: order.id,
        payer_id: payerId,
        kind,
        channel,
        number: number.trim(),
        reference: reference.trim(),
        starts,
        ends,
        units: units ? Number(units) : null,
        lines: [...new Set(codes)].map((hcpcs) => ({ hcpcs })),
      }),
    onSuccess: (made) => {
      toast.success("PAR added successfully.");
      refresh();
      onClose();
      void navigate(`${PAR_PATH}/${made.authorization.id}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Add PAR"
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!payerId || add.isPending} onClick={() => add.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Insurance" required placeholder={insurance.isPending ? "Loading..." : "Select"} options={payers} value={payerId} onChange={(event) => setPayerId(event.target.value)} />
        <SelectField label="Request Type" options={Object.entries(KIND).map(([value, label]) => ({ value, label }))} value={kind} onChange={(event) => setKind(event.target.value as NewCoverageAuthorizationBodyKind)} />
        <SelectField
          label="Submitted By"
          options={[
            { value: "portal", label: "Portal" },
            { value: "fax", label: "Fax" },
            { value: "phone", label: "Phone" },
          ]}
          value={channel}
          onChange={(event) => setChannel(event.target.value as NewCoverageAuthorizationBodyChannel)}
        />
        <TextField label="PAR No" value={number} onChange={(event) => setNumber(event.target.value)} />
        <TextField label="Reference #" value={reference} onChange={(event) => setReference(event.target.value)} />
        <DateField label="Start Date" value={starts} onChange={(event) => setStarts(event.target.value)} />
        <DateField label="End Date" value={ends} onChange={(event) => setEnds(event.target.value)} />
        <TextField label="Units" inputMode="numeric" value={units} onChange={(event) => setUnits(event.target.value.replace(/\D/g, ""))} />
      </FormGrid>
      <h3 className="po-section-title">Products</h3>
      {order.items.map((item) => (
        <Checkbox
          key={item.id}
          label={`${item.code} (Qty ${item.quantity})`}
          checked={codes.includes(item.code)}
          onChange={(event) => setCodes(event.target.checked ? [...codes, item.code] : codes.filter((code) => code !== item.code))}
        />
      ))}
    </Dialog>
  );
}

export function ParTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [adding, setAdding] = useState(false);
  const pars = useQuery({ queryKey: ["classic", "po", "order-pars", tenant.id, order.id], retry: false, queryFn: () => fetchAuthorizations(tenant.id, { order_id: order.id, limit: 100 }) });
  const columns: GridColumn<Authorization>[] = [
    { id: "number", header: "PAR No" },
    { id: "payer_name", header: "Insurance" },
    { id: "kind", header: "Request Type", value: (row) => KIND[row.kind] ?? words(row.kind) },
    { id: "status", header: "Status", value: (row) => AUTH_STATUS[row.status] ?? words(row.status) },
    { id: "submitted_at", header: "Submitted On", value: (row) => mdy(row.submitted_at) },
    { id: "starts", header: "Start Date", value: (row) => mdy(row.starts) },
    { id: "ends", header: "End Date", value: (row) => mdy(row.ends) },
    { id: "units", header: "Units", align: "right" },
    { id: "reference", header: "Reference #" },
  ];
  return (
    <section className="po-panel" aria-label="PAR">
      <div className="po-panel-head" style={{ cursor: "default" }}>
        <span>PAR</span>
        {canChange ? (
          <button type="button" className="cc-btn po-small" style={{ marginLeft: "auto" }} onClick={() => setAdding(true)}>
            Add PAR
          </button>
        ) : null}
      </div>
      <div className="po-panel-body">
        <DataGrid
          label="Order PARs"
          columns={columns}
          rows={pars.data?.rows ?? []}
          rowKey={(row) => row.id}
          loading={pars.isPending}
          error={pars.error ? messageOf(pars.error) : undefined}
          onRowClick={(row) => void navigate(`${PAR_PATH}/${row.id}`)}
          emptyText="No PAR for this order."
        />
      </div>
      {adding ? <AddParDialog order={order} onClose={() => setAdding(false)} /> : null}
    </section>
  );
}
