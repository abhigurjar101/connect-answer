import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { sendFromRecord } from "../../../../features/contacts/recordApi";
import { fetchPeople as fetchDirectoryPeople } from "../../../../features/directory/api";
import { fetchFormNeeds, fetchMedical, inputOf, printForm, saveMedical, saveOrder, type Order } from "../../../../features/orders/api";
import { saveDetails } from "../../../../features/orders/deskApi";
import { fetchDeviceSettings, saveDeviceSettings } from "../../../../features/orders/orderTypesApi";
import { isNoAccess } from "../../../../lib/access";
import { messageOf } from "../../../../lib/api";
import { DateField, Dialog, FormGrid, LoadState, SelectField, TextArea, TextField, useClassicToast } from "../../../components";
import { usePeople } from "../shared/lookups";
import { useDoctors, useFacilities, useOrderDetails, useOrderLists, useRefreshOrder, YES_NO } from "./data";

/**
 * The old "Clinical Information" tab: Doctor Information (the ordering doctor and NPI, the
 * rendering provider, facility and place of service, marketing reps), the diagnosis ICD-10
 * codes for each product, length of need and the doctor's signed date, equipment settings;
 * and the ABN form and DIF guide sheet dialogs. The diagnoses are the order's sealed
 * medical part, loaded only here. The doctor's phone, fax and address come from the
 * directory entry with the ordering NPI; the provider, facility, place of service,
 * marketing reps, signed date, length of need and the DIF guide sheet are the order's
 * working details; the equipment settings are the order type's device settings.
 */

const CLINICAL_DETAILS = ["rendering_provider_id", "facility_id", "place_of_service", "primary_marketing_id", "secondary_marketing_id", "doctor_signed_date", "length_of_need"] as const;
const DIF_DETAILS = ["dif_kind", "dif_length_of_need", "dif_tube_type", "dif_line_a", "dif_line_b"] as const;

/** Only the named fields that differ from what is kept. */
function changedOf(values: Record<string, string>, kept: Record<string, string> | undefined) {
  return Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== (kept?.[key] ?? "")));
}

function AbnDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const needs = useQuery({ queryKey: ["classic", "po", "order-forms", tenant.id, order.id], retry: false, queryFn: () => fetchFormNeeds(tenant.id, order.id) });
  const abn = (needs.data ?? []).find((need) => need.kind.toLowerCase().includes("abn") || need.title.toLowerCase().includes("abn"));
  const lastAbn = abn?.forms.find((form) => form.status !== "void");
  const send = useMutation({
    mutationFn: () => sendFromRecord(tenant.id, order.contact_id, { channel: "email", body: "Your Advance Beneficiary Notice is attached for you to read and sign.", purpose: "care", document_ids: [lastAbn!.current_document_id], days: 14 }),
    onSuccess: (sent) => {
      if (sent.message.problem) toast.error(sent.message.problem);
      else toast.success("ABN Form sent to the patient.");
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const print = useMutation({
    mutationFn: () => printForm(tenant.id, order.id, abn!.kind),
    onSuccess: () => {
      toast.success("ABN Form printed and filed with the order's documents.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="ABN Form"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          <button type="button" className="cc-btn" disabled={!abn || print.isPending} onClick={() => print.mutate()}>
            Print
          </button>
          <button type="button" className="cc-btn" disabled={!lastAbn || send.isPending} title={lastAbn ? "Email the printed ABN to the patient" : "Print the ABN first"} onClick={() => send.mutate()}>
            Send
          </button>
        </>
      }
    >
      <LoadState loading={needs.isPending} error={needs.error}>
        {abn ? (
          <p>The Advance Beneficiary Notice prints from the order as it is now: Notifier, Patient Name, Identification Number, the items (A, B, C) and the options (OPTION 1, 2, 3) for the patient to choose and sign.</p>
        ) : (
          <p className="cc-loading">This order has no ABN form set up. An owner can add the ABN wording under the order form settings.</p>
        )}
      </LoadState>
    </Dialog>
  );
}

function DifDialog({ order, canChange, onClose }: { order: Order; canChange: boolean; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const details = useOrderDetails(order.id);
  const refresh = useRefreshOrder();
  const kept = details.data?.values;
  const [values, setValues] = useState<Record<string, string>>({});
  useEffect(() => setValues(Object.fromEntries(DIF_DETAILS.map((key) => [key, kept?.[key] ?? ""]))), [kept]);
  const set = (key: string, value: string) => setValues((current) => ({ ...current, [key]: value }));
  const editable = canChange && order.status !== "done" && order.status !== "cancelled";
  const save = useMutation({
    mutationFn: () => saveDetails(tenant.id, order.id, changedOf(values, kept)),
    onSuccess: () => {
      toast.success("DIF saved and logged in the order audit.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="DIF Guide Sheet"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          <button type="button" className="cc-btn" disabled={!editable || save.isPending} onClick={() => save.mutate()}>
            Save &amp; Log DIF
          </button>
          <button type="button" className="cc-btn" onClick={() => window.print()}>
            Print
          </button>
        </>
      }
    >
      <LoadState loading={details.isPending} error={details.error}>
        <FormGrid>
          <SelectField
            label="Initial / Revised / Recertification"
            placeholder="Select"
            disabled={!editable}
            options={["Initial", "Revised", "Recertification"].map((value) => ({ value, label: value }))}
            value={values.dif_kind ?? ""}
            onChange={(event) => set("dif_kind", event.target.value)}
          />
          <TextField label="Length of Needed" hint="Months, 1 to 99" inputMode="numeric" disabled={!editable} value={values.dif_length_of_need ?? ""} onChange={(event) => set("dif_length_of_need", event.target.value.replace(/\D/g, "").slice(0, 2))} />
          <TextField label="Tube Types" maxLength={100} disabled={!editable} value={values.dif_tube_type ?? ""} onChange={(event) => set("dif_tube_type", event.target.value)} />
          <TextField label="Line A" maxLength={100} disabled={!editable} value={values.dif_line_a ?? ""} onChange={(event) => set("dif_line_a", event.target.value)} />
          <TextField label="Line B" maxLength={100} disabled={!editable} value={values.dif_line_b ?? ""} onChange={(event) => set("dif_line_b", event.target.value)} />
        </FormGrid>
      </LoadState>
    </Dialog>
  );
}

export function ClinicalInfoTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [doctor, setDoctor] = useState(order.prescriber_name);
  const [npi, setNpi] = useState(order.prescriber_npi);
  const [diagnoses, setDiagnoses] = useState<Record<string, string>>({});
  const [itemNotes, setItemNotes] = useState<Record<string, string>>({});
  const [necessity, setNecessity] = useState("");
  const [dialog, setDialog] = useState<"abn" | "dif" | null>(null);
  const people = usePeople();
  const doctors = useDoctors();
  const facilities = useFacilities();
  const lists = useOrderLists();
  const details = useOrderDetails(order.id);
  const kept = details.data?.values;
  const [clinical, setClinical] = useState<Record<string, string>>({});
  useEffect(() => setClinical(Object.fromEntries(CLINICAL_DETAILS.map((key) => [key, kept?.[key] ?? ""]))), [kept]);
  const setDetail = (key: string, value: string) => setClinical((current) => ({ ...current, [key]: value }));
  const doctorEntry = useQuery({
    queryKey: ["classic", "po", "doctor-by-npi", tenant.id, order.prescriber_npi],
    enabled: /^\d{10}$/.test(order.prescriber_npi ?? ""),
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchDirectoryPeople(tenant.id, { q: order.prescriber_npi, limit: 5 })).rows.find((person) => person.npi === order.prescriber_npi) ?? null;
      } catch {
        return null;
      }
    },
  });
  const doctorAddress = doctorEntry.data ? [doctorEntry.data.line1, doctorEntry.data.line2, doctorEntry.data.city, [doctorEntry.data.state, doctorEntry.data.zip].filter(Boolean).join(" ")].filter(Boolean).join(", ") : "";
  const device = useQuery({
    queryKey: ["classic", "po", "device-settings", tenant.id, order.id],
    retry: false,
    queryFn: () => fetchDeviceSettings(tenant.id, order.id),
  });
  const [settings, setSettings] = useState<Record<string, string>>({});
  useEffect(() => setSettings(device.data?.values ?? {}), [device.data]);
  const deviceFields = useMemo(() => (device.data?.fields ?? []).filter((one) => one.active), [device.data]);
  const medical = useQuery({ queryKey: ["classic", "po", "order-medical", tenant.id, order.id], retry: false, queryFn: () => fetchMedical(tenant.id, order.id) });
  useEffect(() => {
    if (!medical.data) return;
    const codes: Record<string, string> = {};
    const notes: Record<string, string> = {};
    for (const line of medical.data.lines) {
      codes[line.item_id] = (line.diagnoses ?? []).join(", ");
      notes[line.item_id] = line.notes ?? "";
    }
    setDiagnoses(codes);
    setItemNotes(notes);
    setNecessity(medical.data.necessity);
  }, [medical.data]);
  const save = useMutation({
    mutationFn: async () => {
      if (doctor !== order.prescriber_name || npi !== order.prescriber_npi) {
        await saveOrder(tenant.id, order.id, { ...inputOf(order), prescriber_name: doctor.trim(), prescriber_npi: npi.trim() });
      }
      const changed = changedOf(clinical, kept);
      if (Object.keys(changed).length > 0) await saveDetails(tenant.id, order.id, changed);
      if (device.data && deviceFields.some((one) => (settings[one.key] ?? "") !== (device.data.values[one.key] ?? ""))) await saveDeviceSettings(tenant.id, order.id, settings);
      if (medical.data) {
        await saveMedical(tenant.id, order.id, {
          necessity,
          lines: order.items.map((item) => ({
            item_id: item.id,
            diagnoses: (diagnoses[item.id] ?? "")
              .split(/[\s,]+/)
              .map((code) => code.trim().toUpperCase())
              .filter(Boolean),
            notes: itemNotes[item.id] ?? "",
          })),
        });
      }
    },
    onSuccess: () => {
      toast.success("Clinical information saved successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    if (npi.trim() && !/^\d{10}$/.test(npi.trim())) return toast.error("NPI must be 10 digits.");
    save.mutate();
  };
  return (
    <div>
      <section className="po-panel" aria-label="Doctor Information">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Doctor Information
        </div>
        <div className="po-panel-body">
          <FormGrid>
            <TextField label="Ordering Doctor" disabled={!canChange} value={doctor} onChange={(event) => setDoctor(event.target.value)} />
            <TextField label="NPI" disabled={!canChange} inputMode="numeric" maxLength={10} value={npi} onChange={(event) => setNpi(event.target.value.replace(/\D/g, ""))} />
            <TextField label="Phone" readOnly value={doctorEntry.data?.phone ?? ""} hint={order.prescriber_npi && doctorEntry.data === null ? "No directory entry has this NPI." : undefined} />
            <TextField label="Fax" readOnly value={doctorEntry.data?.fax ?? ""} />
            <TextField label="Address" readOnly value={doctorAddress} />
            <SelectField label="Primary/Rendering Provider" placeholder="Select" disabled={!canChange} options={doctors.options} value={clinical.rendering_provider_id ?? ""} onChange={(event) => setDetail("rendering_provider_id", event.target.value)} />
            <SelectField label="Facility" placeholder="Select" disabled={!canChange} options={facilities.options} value={clinical.facility_id ?? ""} onChange={(event) => setDetail("facility_id", event.target.value)} />
            <SelectField label="Place of Service" placeholder="Select" disabled={!canChange} options={lists.optionsOf("place_of_service")} value={clinical.place_of_service ?? ""} onChange={(event) => setDetail("place_of_service", event.target.value)} />
            <SelectField label="Primary Marketing" placeholder="Select" disabled={!canChange} options={people.options} value={clinical.primary_marketing_id ?? ""} onChange={(event) => setDetail("primary_marketing_id", event.target.value)} />
            <SelectField label="Secondary Marketing" placeholder="Select" disabled={!canChange} options={people.options} value={clinical.secondary_marketing_id ?? ""} onChange={(event) => setDetail("secondary_marketing_id", event.target.value)} />
            <DateField label="Doctor Signed Date" disabled={!canChange} value={clinical.doctor_signed_date ?? ""} onChange={(event) => setDetail("doctor_signed_date", event.target.value)} />
            <TextField label="Length of Need" hint="Months, 1 to 99" inputMode="numeric" disabled={!canChange} value={clinical.length_of_need ?? ""} onChange={(event) => setDetail("length_of_need", event.target.value.replace(/\D/g, "").slice(0, 2))} />
          </FormGrid>
        </div>
      </section>
      <section className="po-panel" aria-label="Diagnosis ICD-10 codes">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Diagnosis ICD-10 codes
        </div>
        <div className="po-panel-body">
          {medical.error && isNoAccess(medical.error) ? (
            <div className="cc-alert" data-tone="info">
              {messageOf(medical.error)}
            </div>
          ) : (
            <LoadState loading={medical.isPending} error={medical.error}>
              {order.items.length === 0 ? <p className="cc-loading">Add products on Order Information first.</p> : null}
              {order.items.map((item) => (
                <FormGrid key={item.id}>
                  <TextField label={`${item.code} - ICD Codes`} hint="Comma separated, e.g. G47.33" disabled={!canChange} value={diagnoses[item.id] ?? ""} onChange={(event) => setDiagnoses({ ...diagnoses, [item.id]: event.target.value })} />
                  <TextField label={`${item.code} - Notes`} disabled={!canChange} value={itemNotes[item.id] ?? ""} onChange={(event) => setItemNotes({ ...itemNotes, [item.id]: event.target.value })} />
                </FormGrid>
              ))}
              <TextArea label="Medical Necessity" rows={3} disabled={!canChange} value={necessity} onChange={(event) => setNecessity(event.target.value)} />
            </LoadState>
          )}
        </div>
      </section>
      <section className="po-panel" aria-label="Equipment Settings">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Equipment Settings
        </div>
        <div className="po-panel-body">
          {device.error && isNoAccess(device.error) ? (
            <div className="cc-alert" data-tone="info">
              {messageOf(device.error)}
            </div>
          ) : (
            <LoadState loading={device.isPending} error={device.error}>
              {deviceFields.length === 0 ? <p className="cc-loading">This order type has no equipment settings. An owner adds them under the order type settings.</p> : null}
              <FormGrid>
                {deviceFields.map((one) =>
                  one.kind === "choice" || one.kind === "yes_no" ? (
                    <SelectField
                      key={one.key}
                      label={one.unit ? `${one.label} (${one.unit})` : one.label}
                      placeholder="Select"
                      disabled={!canChange}
                      options={one.kind === "yes_no" ? YES_NO : one.choices.map((choice) => ({ value: choice, label: choice }))}
                      value={settings[one.key] ?? ""}
                      onChange={(event) => setSettings({ ...settings, [one.key]: event.target.value })}
                    />
                  ) : (
                    <TextField
                      key={one.key}
                      label={one.unit ? `${one.label} (${one.unit})` : one.label}
                      inputMode={one.kind === "number" ? "decimal" : undefined}
                      disabled={!canChange}
                      value={settings[one.key] ?? ""}
                      onChange={(event) => setSettings({ ...settings, [one.key]: event.target.value })}
                    />
                  ),
                )}
              </FormGrid>
            </LoadState>
          )}
        </div>
      </section>
      <div className="po-order-bar">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("abn")}>
          ABN Form
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("dif")}>
          DIF Guide Sheet
        </button>
        {canChange ? (
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        ) : null}
      </div>
      {dialog === "abn" ? <AbnDialog order={order} onClose={() => setDialog(null)} /> : null}
      {dialog === "dif" ? <DifDialog order={order} canChange={canChange} onClose={() => setDialog(null)} /> : null}

    </div>
  );
}
