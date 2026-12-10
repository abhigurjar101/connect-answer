import {
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet,
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut,
  type ReferenceList,
  type ReferenceOption,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchBuckets } from "../../../../features/orders/deskApi";
import { cloneOrderType, EMPTY_SETUP, fetchTypeSetup, saveTypeSetup } from "../../../../features/orders/orderTypesApi";
import { guarded } from "../../../../lib/access";
import { Card, Checkbox, Dialog, FormGrid, LoadState, SelectField, Tabs, TextField, useClassicAccess, useConfirm } from "../../../components";
import "../admin.css";
import { GridButtons, useAdminAction, useTenantId } from "../shared";
import { AiConfigTab, OrderTypeDetail, setupKey, useOrdersList } from "./OrderTypeDetail";
import "./tenant.css";

/**
 * The old "Order Type" page: the order type list on the left (Search, Show Inactive /
 * Show Active, Expand All / Collapse All) and, for the chosen type, the "Order Type" tab
 * (validation, config, shipping, integration, product defaults, equipment settings,
 * communication, ICD codes, documents, resupply questions) and the "AI Config" tab.
 * Order types are the orders module's `order_type` list of values.
 */

export const ORDER_TYPE_LIST = { owner: "orders", key: "order_type" };

export const fetchOrderTypeList = (tenantId: string): Promise<ReferenceList | null> =>
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId, { owner: ORDER_TYPE_LIST.owner }).then(
    (found) => found.lists.find((list) => list.key === ORDER_TYPE_LIST.key) ?? null,
  );

export const saveOrderTypes = (tenantId: string, options: ReferenceOption[]) =>
  guarded("reference.lists.change", "changing order types", () =>
    saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut(tenantId, ORDER_TYPE_LIST.owner, ORDER_TYPE_LIST.key, { options }),
  );

export const orderTypesKey = (tenantId: string) => ["classic", "admin", "order-types", tenantId];

/** A code for a new type from its description: lower case words joined by "_". */
export function codeOf(label: string, taken: string[]): string {
  const base = label.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "type";
  let code = base;
  for (let n = 2; taken.includes(code); n += 1) code = `${base}_${n}`;
  return code;
}

export function OrderTypesPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const list = useQuery({ queryKey: orderTypesKey(tenantId), queryFn: () => fetchOrderTypeList(tenantId) });
  const [search, setSearch] = useState("");
  const [inactive, setInactive] = useState(false);
  const [open, setOpen] = useState(true);
  const [chosen, setChosen] = useState("");
  const [editing, setEditing] = useState<ReferenceOption | "new" | null>(null);
  const [cloning, setCloning] = useState(false);
  const options = list.data?.options ?? [];
  const shown = options.filter(
    (option) => (inactive ? option.active === false : option.active !== false) && option.label.toLowerCase().includes(search.trim().toLowerCase()),
  );
  const current = options.find((option) => option.code === chosen) ?? shown[0];
  const canChange = access.canWrite("reference.lists.change") || access.canManage;

  return (
    <div className="ca-admin-page">
      <LoadState loading={list.isPending} error={list.error} onRetry={() => void list.refetch()}>
        <div className="ca-admin-split">
          <section className="cc-card ca-admin-tree" aria-label="Order types">
            <div className="cc-card-body">
              <TextField label="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
              <GridButtons>
                <button type="button" className="ca-admin-link" onClick={() => setInactive(!inactive)}>
                  {inactive ? "Show Active" : "Show Inactive"}
                </button>
                <button type="button" className="ca-admin-link" onClick={() => setOpen(true)}>
                  Expand All
                </button>
                <button type="button" className="ca-admin-link" onClick={() => setOpen(false)}>
                  Collapse All
                </button>
              </GridButtons>
              {canChange ? (
                <GridButtons>
                  <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                    Add Order Type
                  </button>
                  <button type="button" className="cc-btn cc-btn-stroked" disabled={!current} onClick={() => setCloning(true)}>
                    Clone Order Type
                  </button>
                </GridButtons>
              ) : null}
              {open ? (
                <ul className="ca-admin-tree-list">
                  {shown.map((option) => (
                    <li key={option.code}>
                      <button
                        type="button"
                        aria-current={current?.code === option.code ? "true" : undefined}
                        onClick={() => setChosen(option.code)}
                      >
                        {option.label}
                      </button>
                      {canChange ? (
                        <button type="button" className="ca-admin-link" aria-label={`Edit ${option.label}`} onClick={() => setEditing(option)}>
                          Edit
                        </button>
                      ) : null}
                    </li>
                  ))}
                  {!shown.length ? <li className="ca-admin-empty">No order types</li> : null}
                </ul>
              ) : null}
            </div>
          </section>
          <div className="ca-admin-split-main">
            {current ? (
              <Tabs
                label="Order type"
                items={[
                  { id: "detail", label: "Order Type", content: <OrderTypeDetail key={current.code} orderType={current} /> },
                  { id: "aiConfig", label: "AI Config", content: <AiConfigTab key={current.code} orderType={current.code} /> },
                ]}
              />
            ) : (
              <Card>
                <p>Choose an order type on the left.</p>
              </Card>
            )}
          </div>
        </div>
      </LoadState>
      {editing ? (
        <OrderTypePopup option={editing === "new" ? null : editing} options={options} onClose={() => setEditing(null)} onSaved={(code) => setChosen(code)} />
      ) : null}
      {cloning && current ? <ClonePopup source={current} options={options} onClose={() => setCloning(false)} onSaved={(code) => setChosen(code)} /> : null}
    </div>
  );
}

/** "Clone Order Type": a new type with the chosen type's whole setup. */
function ClonePopup({
  source,
  options,
  onClose,
  onSaved,
}: {
  source: ReferenceOption;
  options: ReferenceOption[];
  onClose: () => void;
  onSaved: (code: string) => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [label, setLabel] = useState(`${source.label} (copy)`);
  const [error, setError] = useState<string>();
  const save = async () => {
    const text = label.trim();
    if (!text) return setError("Description is Required");
    if (options.some((item) => item.label.toLowerCase() === text.toLowerCase())) return setError("An order type with this description already exists");
    setError(undefined);
    const code = codeOf(text, options.map((item) => item.code))
      .toUpperCase()
      .slice(0, 20);
    await action.run(() => cloneOrderType(tenantId, source.code, code, text), "Order Type cloned successfully.", {
      refresh: [orderTypesKey(tenantId)],
      after: (made) => {
        onSaved(made.code);
        onClose();
      },
    });
  };
  return (
    <Dialog
      title="Clone Order Type"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>
        A new order type with the setup of <strong>{source.label}</strong>: its lines, diagnoses, documents, messages, device settings, approval and
        configuration.
      </p>
      <FormGrid>
        <TextField label="Description" required value={label} error={error} onChange={(event) => setLabel(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

/** The old order type popup: Description, Bucket Type, Compliance Days, Bucket Line. */
function OrderTypePopup({
  option,
  options,
  onClose,
  onSaved,
}: {
  option: ReferenceOption | null;
  options: ReferenceOption[];
  onClose: () => void;
  onSaved: (code: string) => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const confirm = useConfirm();
  const [label, setLabel] = useState(option?.label ?? "");
  const [error, setError] = useState<string>();
  const refresh = [orderTypesKey(tenantId)];
  const bucketTypes = useOrdersList("order_bucket_type");
  const buckets = useQuery({ queryKey: ["classic", "admin", "order-buckets", tenantId], queryFn: () => fetchBuckets(tenantId) });
  const saved = useQuery({ queryKey: setupKey(tenantId, option?.code ?? ""), enabled: Boolean(option), queryFn: () => fetchTypeSetup(tenantId, option!.code) });
  const [bucket, setBucket] = useState<{ type?: string; id?: string; days?: string }>({});
  const bucketType = bucket.type ?? saved.data?.bucket_type ?? "";
  const bucketId = bucket.id ?? saved.data?.bucket_id ?? "";
  const days = bucket.days ?? (saved.data?.compliance_days ? String(saved.data.compliance_days) : "");
  const [daysError, setDaysError] = useState<string>();

  const save = async () => {
    const text = label.trim();
    if (!text) {
      setError("Description is Required");
      return;
    }
    if (options.some((item) => item.label.toLowerCase() === text.toLowerCase() && item.code !== option?.code)) {
      setError("An order type with this description already exists");
      return;
    }
    setError(undefined);
    const compliance = days.trim() ? Number(days) : null;
    if (compliance !== null && (!Number.isInteger(compliance) || compliance < 1 || compliance > 3650)) {
      setDaysError("Enter 1 to 3650 days");
      return;
    }
    setDaysError(undefined);
    const code = option?.code ?? codeOf(text, options.map((item) => item.code));
    const next = option
      ? options.map((item) => (item.code === option.code ? { ...item, label: text } : item))
      : [...options, { code, label: text, active: true }];
    const before = saved.data ?? EMPTY_SETUP;
    const bucketChanged = bucketType !== before.bucket_type || (bucketId || null) !== before.bucket_id || compliance !== before.compliance_days;
    await action.run(
      async () => {
        await saveOrderTypes(tenantId, next);
        if (bucketChanged)
          await saveTypeSetup(tenantId, code, { ...EMPTY_SETUP, ...before, bucket_type: bucketType, bucket_id: bucketId || null, compliance_days: compliance });
      },
      option ? "Order Type updated successfully." : "Order Type added successfully.",
      {
      refresh: [...refresh, setupKey(tenantId, code)],
      after: () => {
        onSaved(code);
        onClose();
      },
    });
  };

  const toggle = async () => {
    if (!option) return;
    const active = option.active !== false;
    if (!(await confirm({ message: `${active ? "Deactivate" : "Activate"} ${option.label}?`, danger: active }))) return;
    const next = options.map((item) => (item.code === option.code ? { ...item, active: !active } : item));
    await action.run(() => saveOrderTypes(tenantId, next), "Order Type updated successfully.", { refresh, after: onClose });
  };

  return (
    <Dialog
      title={option ? "Edit Order Type" : "Add Order Type"}
      onClose={onClose}
      actions={
        <>
          {option ? (
            <button type="button" className="cc-btn cc-btn-stroked" disabled={action.busy} onClick={() => void toggle()}>
              {option.active === false ? "Activate" : "Deactivate"}
            </button>
          ) : null}
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Description" required value={label} error={error} onChange={(event) => setLabel(event.target.value)} />
        <SelectField
          label="Bucket Type"
          placeholder="Select"
          options={bucketTypes}
          value={bucketType}
          hint={bucketTypes.length ? undefined : "Add values to the Order bucket type list first."}
          onChange={(event) => setBucket({ ...bucket, type: event.target.value })}
        />
        <TextField label="Compliance Days" type="number" value={days} error={daysError} onChange={(event) => setBucket({ ...bucket, days: event.target.value })} />
        <SelectField
          label="Bucket Line"
          placeholder="Select"
          options={(buckets.data ?? []).map((item) => ({ value: item.id, label: item.name }))}
          value={bucketId}
          onChange={(event) => setBucket({ ...bucket, id: event.target.value })}
        />
      </FormGrid>
      <Checkbox label="Active" checked={option?.active !== false} disabled />
    </Dialog>
  );
}
