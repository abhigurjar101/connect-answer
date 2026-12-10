import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addReport, monitor } from "../../../../features/compliance/api";
import { quickAdd } from "../../../../features/contacts/recordApi";
import { messageOf } from "../../../../lib/api";
import { DateField, Dialog, FileUpload, FormGrid, SelectField, TextField, useClassicToast } from "../../../components";
import { useRefreshCompliance } from "./actions";
import { COMPLIANCE_BASE, todayIso, useBranchNames } from "./data";

/**
 * The old Add Patient choices "Quick Add" and "Create With Report": the patient's name,
 * birth date and phone, the device's item code, its setup date and branch; Create With
 * Report also takes the compliance report. Saving adds the patient with a first order of
 * the device (contacts' quick add), starts monitoring it from the setup date and, with a
 * report, gives the report to be read for its days (nothing is kept as usage until a person
 * accepts them). A likely duplicate patient is shown first, to add anyway or cancel.
 */

interface Values {
  firstName: string;
  lastName: string;
  dob: string;
  mobile: string;
  branchId: string;
  code: string;
  setupOn: string;
}

const EMPTY: Values = { firstName: "", lastName: "", dob: "", mobile: "", branchId: "", code: "E0601", setupOn: todayIso() };

function base64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(reader.error ?? new Error("The file could not be read."));
    reader.readAsDataURL(file);
  });
}

export function QuickAddDialog({ withReport, onClose }: { withReport: boolean; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const navigate = useNavigate();
  const refresh = useRefreshCompliance();
  const branches = useBranchNames();
  const [values, setValues] = useState<Values>(EMPTY);
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<Partial<Record<keyof Values | "file", string>>>({});
  const [duplicates, setDuplicates] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<Values>) => setValues((current) => ({ ...current, ...patch }));

  const check = () => {
    const found: typeof errors = {};
    if (!values.firstName.trim()) found.firstName = "First Name is a required field.";
    if (!values.lastName.trim()) found.lastName = "Last Name is a required field.";
    if (!values.dob) found.dob = "Birth Date is a required field.";
    if (!values.code.trim()) found.code = "Item Code is a required field.";
    if (!values.setupOn) found.setupOn = "Setup Date is a required field.";
    else if (values.setupOn > todayIso()) found.setupOn = "The setup date cannot be in the future.";
    if (withReport && !file) found.file = "Choose the compliance report.";
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  const save = async (allowDuplicate: boolean) => {
    if (!check()) return;
    setBusy(true);
    try {
      const code = values.code.trim().toUpperCase();
      const added = await quickAdd(
        tenant.id,
        {
          first_name: values.firstName.trim(),
          last_name: values.lastName.trim(),
          dob: values.dob,
          ...(values.mobile.trim() ? { mobile: values.mobile.trim() } : {}),
          ...(values.branchId ? { branch_id: values.branchId } : {}),
          ...(allowDuplicate ? { allow_duplicate: true } : {}),
        },
        { order_type: "", branch_id: values.branchId || null, needed_date: "", lines: [{ code, quantity: 1 }] },
      );
      if (!added.contact || !added.order_id) {
        setDuplicates(added.duplicates.map((person) => `${person.first_name} ${person.last_name}${person.dob ? ` (${person.dob})` : ""}`));
        return;
      }
      const device = await monitor(tenant.id, { contact_id: added.contact.id, order_id: added.order_id, item_code: code, setup_on: values.setupOn });
      if (withReport && file) {
        await addReport(tenant.id, device.id, { title: file.name, content_type: file.type || "application/pdf", data: await base64(file) });
      }
      toast.success(withReport ? "Patient added and report sent for reading." : "Patient added successfully.");
      await refresh();
      onClose();
      void navigate(`${COMPLIANCE_BASE}/devices/${device.id}/report`);
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={withReport ? "Create With Report" : "Quick Add"}
      width={640}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          {duplicates ? (
            <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void save(true)}>
              Add Anyway
            </button>
          ) : (
            <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void save(false)}>
              Save
            </button>
          )}
        </>
      }
    >
      {duplicates ? (
        <div className="cc-alert" data-tone="warning" role="alert">
          This may be someone already here: {duplicates.join(", ")}.
        </div>
      ) : null}
      <FormGrid>
        <TextField label="First Name" required maxLength={60} value={values.firstName} error={errors.firstName} onChange={(event) => set({ firstName: event.target.value })} />
        <TextField label="Last Name" required maxLength={60} value={values.lastName} error={errors.lastName} onChange={(event) => set({ lastName: event.target.value })} />
        <DateField label="Birth Date" required max={todayIso()} value={values.dob} error={errors.dob} onChange={(event) => set({ dob: event.target.value })} />
        <TextField label="Cell Phone#" maxLength={20} value={values.mobile} onChange={(event) => set({ mobile: event.target.value })} />
        <SelectField
          label="Branch Office"
          placeholder="Select"
          options={branches.list.map((branch) => ({ value: branch.id, label: branch.name }))}
          value={values.branchId}
          onChange={(event) => set({ branchId: event.target.value })}
        />
        <TextField label="Item Code" required maxLength={20} value={values.code} error={errors.code} onChange={(event) => set({ code: event.target.value })} />
        <DateField label="Setup Date" required max={todayIso()} value={values.setupOn} error={errors.setupOn} onChange={(event) => set({ setupOn: event.target.value })} />
      </FormGrid>
      {withReport ? (
        <>
          <FileUpload multiple={false} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt" label="Drop the compliance report here or click to browse" onFiles={(files) => setFile(files[0] ?? null)} />
          {errors.file ? (
            <p className="cc-field-error" role="alert">
              {errors.file}
            </p>
          ) : null}
        </>
      ) : null}
    </Dialog>
  );
}
