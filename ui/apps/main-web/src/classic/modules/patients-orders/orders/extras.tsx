import { useMutation, useQuery } from "@tanstack/react-query";
import { Pause, Play, Square } from "lucide-react";
import { useEffect, useRef, useState, type PointerEvent } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchOrderPrices } from "../../../../features/billing/api";
import type { Contact } from "../../../../features/contacts/api";
import { sendFromRecord } from "../../../../features/contacts/recordApi";
import { fetchEligibility } from "../../../../features/coverage/api";
import { buyLabel, fetchInsurance, fetchRates, fetchShippingDefaults, SIGNATURE, type Order, type Rate, type Signature } from "../../../../features/orders/api";
import { fetchCalls, fetchEstimate, makeEstimate, startCall, stopCall } from "../../../../features/orders/deskApi";
import { messageOf } from "../../../../lib/api";
import { Checkbox, Dialog, FormGrid, LoadState, SelectField, TextField, useClassicToast } from "../../../components";
import { money } from "../shared/format";
import { useBranches } from "../shared/lookups";
import { useRefreshOrder } from "./data";

/**
 * Smaller pieces of the old order page: the Financial Responsibilities panel, the call
 * timer, the Print Shipping dialog and the signature pad used when a form is signed.
 */

/** "Financial Responsibilities" (the old order-finacial-info panel): who pays, in order,
 *  the order's charge and allowed totals from the fee schedule, the patient's share from
 *  billing's latest estimate (made here on request), and whether the primary payer's last
 *  eligibility answer said in or out of network. */
export function FinancialInfo({ order }: { order: Order }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const insurance = useQuery({ queryKey: ["classic", "po", "order-insurance", tenant.id, order.id], retry: false, queryFn: () => fetchInsurance(tenant.id, order.id) });
  const estimate = useQuery({
    queryKey: ["classic", "po", "order-estimate", tenant.id, order.id],
    retry: false,
    queryFn: async () => {
      try {
        return await fetchEstimate(tenant.id, order.id);
      } catch {
        return null;
      }
    },
  });
  const primary = insurance.data?.policies[0]?.policy_id;
  const network = useQuery({
    queryKey: ["classic", "po", "order-network", tenant.id, primary],
    enabled: Boolean(primary),
    retry: false,
    queryFn: async () => {
      try {
        const found = (await fetchEligibility(tenant.id, { policy_id: primary!, limit: 1 })).rows[0];
        return found ? found.in_network : null;
      } catch {
        return null;
      }
    },
  });
  const estimating = useMutation({
    mutationFn: () => makeEstimate(tenant.id, order.id),
    onSuccess: () => void estimate.refetch(),
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const prices = useQuery({
    queryKey: ["classic", "po", "order-prices", tenant.id, order.id, order.items.length],
    retry: false,
    queryFn: async () => {
      try {
        return await fetchOrderPrices(tenant.id, order.id);
      } catch {
        return null;
      }
    },
  });
  const charge = (prices.data?.items ?? []).reduce((sum, line) => sum + (line.quote.total_cents ?? 0), 0);
  const allowed = (prices.data?.items ?? []).reduce((sum, line) => sum + (line.quote.allowed_cents ?? 0) * line.quote.quantity, 0);
  return (
    <div className="po-financial" aria-label="Financial Responsibilities">
      <LoadState loading={insurance.isPending} error={insurance.error}>
        <dl className="po-facts">
          <div>
            <dt>Self Pay</dt>
            <dd>{order.self_pay || insurance.data?.self_pay ? "Yes" : "No"}</dd>
          </div>
          {(insurance.data?.policies ?? []).map((policy) => (
            <div key={policy.policy_id}>
              <dt>{policy.rank_label}</dt>
              <dd>
                {policy.payer_name}
                {policy.plan_name ? ` (${policy.plan_name})` : ""}
              </dd>
            </div>
          ))}
          <div>
            <dt>Total Charge</dt>
            <dd>{money(charge)}</dd>
          </div>
          <div>
            <dt>Total Allowed</dt>
            <dd>{money(allowed)}</dd>
          </div>
          <div>
            <dt>Patient Responsibility</dt>
            <dd>
              {estimate.data ? (
                money(estimate.data.patient_cents)
              ) : order.self_pay ? (
                money(charge)
              ) : (
                <button type="button" className="po-link" disabled={estimating.isPending || order.items.length === 0} onClick={() => estimating.mutate()}>
                  Estimate
                </button>
              )}
            </dd>
          </div>
          <div>
            <dt>Network</dt>
            <dd>{network.data == null ? (primary ? "Not checked" : "") : network.data ? "In network" : "Out of network"}</dd>
          </div>
        </dl>
      </LoadState>
    </div>
  );
}

const clock = (seconds: number) => {
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor((seconds % 3600) / 60))}:${pad(seconds % 60)}`;
};

/** The old order call timer, logged on the order: Start begins a call on the order, Pause
 *  ends that stretch (its time is logged) and Start begins the next; Stop ends the call and
 *  clears the clock. The clock shows the time on the phone since the timer was opened. */
export function CallTimer({ order }: { order: Order }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [logged, setLogged] = useState(0);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const calls = useQuery({ queryKey: ["classic", "po", "order-calls", tenant.id, order.id], retry: false, queryFn: () => fetchCalls(tenant.id, order.id) });
  const running = calls.data?.running ?? null;
  useEffect(() => setStartedAt(running ? Date.parse(running.started_at) : null), [running]);
  useEffect(() => {
    if (startedAt === null) return undefined;
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [startedAt]);
  const start = useMutation({
    mutationFn: () => startCall(tenant.id, order.id, "out"),
    onSuccess: (log) => {
      setNow(Date.now());
      setStartedAt(log.running ? Date.parse(log.running.started_at) : Date.now());
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const stop = useMutation({
    mutationFn: async (clear: boolean) => ({ log: await stopCall(tenant.id, order.id), clear }),
    onSuccess: ({ log, clear }) => {
      const last = log.calls.filter((call) => call.ended_at && call.seconds !== null).sort((a, b) => (b.ended_at ?? "").localeCompare(a.ended_at ?? ""))[0];
      setLogged(clear ? 0 : logged + (last?.seconds ?? 0));
      setStartedAt(null);
      if (clear) toast.success("Call time logged on the order.");
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const live = startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000));
  const busy = start.isPending || stop.isPending;
  return (
    <span className="po-order-icons" aria-label="Call timer">
      <span className="po-timer">{clock(logged + live)}</span>
      <button
        type="button"
        className="po-round"
        title={startedAt !== null ? "Pause" : "Start"}
        aria-label={startedAt !== null ? "Pause call timer" : "Start call timer"}
        disabled={busy}
        onClick={() => (startedAt !== null ? stop.mutate(false) : start.mutate())}
      >
        {startedAt !== null ? <Pause size={14} aria-hidden /> : <Play size={14} aria-hidden />}
      </button>
      <button
        type="button"
        className="po-round"
        title="Stop"
        aria-label="Stop call timer"
        disabled={busy}
        onClick={() => {
          if (startedAt !== null) stop.mutate(true);
          else setLogged(0);
        }}
      >
        <Square size={14} aria-hidden />
      </button>
    </span>
  );
}


/** "Print Shipping": ship from the branch to the patient, one package, the carrier's
 *  services with their rates, then buy the label (filed as a document of the order). */
export function PrintShippingDialog({ order, patient, onClose }: { order: Order; patient: Contact | undefined; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const branches = useBranches();
  const [name, setName] = useState(patient ? `${patient.first_name} ${patient.last_name}` : "");
  const [line1, setLine1] = useState(patient?.address ?? "");
  const [city, setCity] = useState(patient?.city ?? "");
  const [state, setState] = useState(patient?.state ?? "");
  const [zip, setZip] = useState(patient?.zip ?? "");
  const [phone, setPhone] = useState(patient?.phone || patient?.mobile || "");
  const [weight, setWeight] = useState("");
  const [length, setLength] = useState("");
  const [width, setWidth] = useState("");
  const [height, setHeight] = useState("");
  const [rates, setRates] = useState<Rate[] | null>(null);
  const [chosen, setChosen] = useState("");
  const [box, setBox] = useState("");
  const [signature, setSignature] = useState<Signature>("none");
  const [reference, setReference] = useState("");
  const [declared, setDeclared] = useState("");
  const declaredCents = Math.round(Number(declared || "0") * 100);
  const declaredBad = !Number.isFinite(declaredCents) || declaredCents < 0 || declaredCents > 5_000_000;
  const email = patient?.email ?? "";
  const [emailTracking, setEmailTracking] = useState(Boolean(email));
  const boxes = useQuery({
    queryKey: ["classic", "po", "shipping-boxes", tenant.id],
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchShippingDefaults(tenant.id)).filter((one) => one.box_name);
      } catch {
        return [];
      }
    },
  });
  const pickBox = (key: string) => {
    setBox(key);
    const found = (boxes.data ?? []).find((one) => `${one.order_type}|${one.box_name}` === key);
    if (!found) return;
    const inches = (mm: number | null | undefined) => (mm ? (mm / 25.4).toFixed(1).replace(/\.0$/, "") : "");
    setLength(inches(found.length_mm));
    setWidth(inches(found.width_mm));
    setHeight(inches(found.height_mm));
    if (found.weight_grams) setWeight((found.weight_grams / 453.592).toFixed(1).replace(/\.0$/, ""));
    if (found.signature) setSignature(found.signature as Signature);
  };
  const shipTo = { name, line1, city, state, postal_code: zip, phone };
  const inchesToMm = (value: string) => (value ? Math.round(Number(value) * 25.4) : undefined);
  const packages = [{ weight_grams: Math.round(Number(weight || "0") * 453.592), length_mm: inchesToMm(length), width_mm: inchesToMm(width), height_mm: inchesToMm(height), reference: reference.trim(), declared_cents: declaredBad ? 0 : declaredCents }];
  const rate = useMutation({
    mutationFn: () => fetchRates(tenant.id, order.id, shipTo, packages),
    onSuccess: (found) => {
      setRates(found);
      setChosen("");
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const buy = useMutation({
    mutationFn: () => {
      const [carrier, service] = chosen.split("|");
      return buyLabel(tenant.id, order.id, shipTo, packages, carrier ?? "", service ?? "", { signature });
    },
    onSuccess: async (shipment) => {
      toast.success("Shipping label created successfully.");
      refresh();
      onClose();
      if (emailTracking && email && shipment.tracking_number) {
        try {
          await sendFromRecord(tenant.id, order.contact_id, {
            channel: "email",
            body: `Your order ${order.number} has shipped with ${shipment.carrier}. Tracking number: ${shipment.tracking_number}.`,
            purpose: "transactional",
            document_ids: [],
            days: 7,
          });
        } catch (caught) {
          toast.error(messageOf(caught));
        }
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const ready = name && line1 && city && state && zip && Number(weight) > 0 && !declaredBad;
  return (
    <Dialog
      title="Print Shipping"
      onClose={onClose}
      width={760}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={!ready || rate.isPending} onClick={() => rate.mutate()}>
            Get Rates
          </button>
          <button type="button" className="cc-btn" disabled={!chosen || declaredBad || buy.isPending} onClick={() => buy.mutate()}>
            Print
          </button>
        </>
      }
    >
      <h3 className="po-section-title">Ship From</h3>
      <FormGrid>
        <TextField label="Branch" value={branches.nameOf(order.branch_id)} readOnly />
      </FormGrid>
      <h3 className="po-section-title">Ship To</h3>
      <FormGrid>
        <TextField label="Patient Name" required value={name} onChange={(event) => setName(event.target.value)} />
        <TextField label="Address Line" required value={line1} onChange={(event) => setLine1(event.target.value)} />
        <TextField label="City" required value={city} onChange={(event) => setCity(event.target.value)} />
        <TextField label="State" required value={state} onChange={(event) => setState(event.target.value.toUpperCase().slice(0, 2))} />
        <TextField label="Zip" required placeholder="xxxxx-xxxx" value={zip} onChange={(event) => setZip(event.target.value)} />
        <TextField label="Phone" value={phone} onChange={(event) => setPhone(event.target.value)} />
        <TextField label="Email" readOnly value={email} hint={email ? undefined : "The patient has no email address."} />
        <Checkbox label="Email the tracking number" disabled={!email} checked={emailTracking} onChange={(event) => setEmailTracking(event.target.checked)} />
      </FormGrid>
      <h3 className="po-section-title">Package</h3>
      <FormGrid>
        <SelectField
          label="Package Type"
          placeholder="Custom"
          options={(boxes.data ?? []).map((one) => ({ value: `${one.order_type}|${one.box_name}`, label: one.box_name ?? "" }))}
          value={box}
          onChange={(event) => pickBox(event.target.value)}
        />
        <TextField label="Weight (lbs)" required placeholder="Weight (lbs)" value={weight} onChange={(event) => setWeight(event.target.value)} />
        <TextField label="Length" placeholder="Length" value={length} onChange={(event) => setLength(event.target.value)} hint="Dimensions in inches" />
        <TextField label="Width" placeholder="Width" value={width} onChange={(event) => setWidth(event.target.value)} />
        <TextField label="Height" placeholder="Height" value={height} onChange={(event) => setHeight(event.target.value)} />
        <SelectField label="Signature Type" options={Object.entries(SIGNATURE).map(([value, label]) => ({ value, label }))} value={signature} onChange={(event) => setSignature(event.target.value as Signature)} />
        <TextField
          label="Monetary Value"
          inputMode="decimal"
          placeholder="0.00"
          hint="Declared to the carrier; blank keeps its standard cover."
          value={declared}
          error={declaredBad ? "Enter an amount from 0 to 50,000." : undefined}
          onChange={(event) => setDeclared(event.target.value.replace(/[^\d.]/g, ""))}
        />
        <TextField label="Reference No. 1" maxLength={35} value={reference} onChange={(event) => setReference(event.target.value)} />

        <TextField label="Reference No. 2" readOnly value={order.number} hint="The order number, printed on the label." />

      </FormGrid>
      <h3 className="po-section-title">Service</h3>
      {rates === null ? (
        <p className="cc-loading">Fill in the package and choose Get Rates.</p>
      ) : rates.length === 0 ? (
        <p className="cc-loading">No services were offered for this package.</p>
      ) : (
        <SelectField
          label="UPS Service"
          placeholder="Select"
          options={rates.map((one) => ({
            value: `${one.carrier}|${one.service}`,
            label: `${one.carrier} ${one.service}: ${money(one.amount_cents)}${one.days ? ` (${one.days} days)` : ""}`,
          }))}
          value={chosen}
          onChange={(event) => setChosen(event.target.value)}
        />
      )}
    </Dialog>
  );
}

/** The old signature pad: draw with the mouse or a finger; `onChange` gets a PNG data URL
 *  (or "" when cleared). */
export function SignaturePad({ onChange }: { onChange: (drawing: string) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const drawing = useRef(false);
  const point = (event: PointerEvent<HTMLCanvasElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };
  const context = () => canvas.current?.getContext("2d") ?? null;
  return (
    <div>
      <canvas
        ref={canvas}
        className="po-signature"
        width={600}
        height={140}
        aria-label="Signature pad"
        onPointerDown={(event) => {
          const ctx = context();
          if (!ctx) return;
          drawing.current = true;
          const at = point(event);
          ctx.beginPath();
          ctx.moveTo(at.x, at.y);
        }}
        onPointerMove={(event) => {
          const ctx = context();
          if (!drawing.current || !ctx) return;
          const at = point(event);
          ctx.lineTo(at.x, at.y);
          ctx.stroke();
        }}
        onPointerUp={() => {
          drawing.current = false;
          onChange(canvas.current?.toDataURL("image/png") ?? "");
        }}
      />
      <button
        type="button"
        className="cc-btn cc-btn-stroked po-small"
        onClick={() => {
          const ctx = context();
          if (ctx && canvas.current) ctx.clearRect(0, 0, canvas.current.width, canvas.current.height);
          onChange("");
        }}
      >
        Clear
      </button>
    </div>
  );
}
