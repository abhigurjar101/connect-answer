import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { inputOf, saveContact } from "../../../../features/contacts/api";
import { type Policy } from "../../../../features/coverage/api";
import { detailInputOf, LIVE_CYCLES, NETWORK, saveCycleDetail, type OrderDetailInput } from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import {
  AddressBlock,
  DataGrid,
  DateField,
  FormGrid,
  SelectField,
  TextField,
  useClassicAccess,
  useClassicToast,
  zipError,
  type AddressValue,
  type GridColumn,
} from "../../../components";
import { useManagedOrder } from "./PatientManagement";
import {
  branchName,
  choices,
  dateText,
  managementPath,
  doctorName,
  memberOptions,
  todayIso,
  useBranches,
  useDirectory,
  useLists,
  usePeople,
  usePrograms,
  workflowText,
} from "./shared";

const NAME = /^[a-zA-Z0-9 .'-]*$/;

const POLICY_COLUMNS: GridColumn<Policy>[] = [
  { id: "level", header: "Insurance Type", value: (row) => row.level.replace(/^\w/, (first) => first.toUpperCase()) },
  { id: "payer_name", header: "Insurance" },
  { id: "member_id", header: "Policy #" },
  { id: "group_number", header: "Group #" },
  { id: "starts", header: "Start Date", value: (row) => dateText(row.starts) },
  { id: "ends", header: "End Date", value: (row) => dateText(row.ends) },
  { id: "in_force", header: "Status", value: (row) => (row.in_force ? "Active" : "Inactive") },
];

/**
 * The old Edit Detail tab of a resupply order: Patient Information (name, date of birth,
 * gender, address, timezone), Insurance Information, Financial Responsibilities, and the
 * Order Information panel. The patient's fields save to the contact; the owner, assignee
 * and order fields save to the cycle, and its draft order is made with them. Once the
 * cycle is closed they are read only. From Contact Patient (`editDetail/editFlg`) the
 * button reads "Save & Continue" and goes back there.
 */

const STAT_OPTIONS = [
  { value: "no", label: "No" },
  { value: "yes", label: "Yes" },
];
export function EditDetail({ editFlg }: { editFlg: boolean }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const canSaveContact = access.canWrite("contacts.change");
  const { cycle, contact, policies, refresh } = useManagedOrder();
  const canSaveOrder = access.canWrite("resupply.change") && (LIVE_CYCLES as readonly string[]).includes(cycle.status);
  const canSave = canSaveContact || canSaveOrder;
  const lists = useLists();
  const programs = usePrograms();
  const branches = useBranches();
  const people = usePeople();
  const directory = useDirectory();
  const [order, setOrder] = useState<OrderDetailInput>(() => detailInputOf(cycle));
  const setOrderField = (patch: Partial<OrderDetailInput>) => setOrder((current) => ({ ...current, ...patch }));
  const diagnoses = [0, 1, 2, 3].map((index) => order.diagnoses?.[index] ?? "");
  const members = memberOptions(people.members);

  const [first, setFirst] = useState(contact.first_name);
  const [middle, setMiddle] = useState(contact.middle_name);
  const [last, setLast] = useState(contact.last_name);
  const [dob, setDob] = useState(contact.dob);
  const [gender, setGender] = useState(contact.gender);
  const [address, setAddress] = useState<AddressValue>({
    line1: contact.address,
    line2: contact.address2,
    city: contact.city,
    state: contact.state,
    postal_code: contact.zip,
    timezone: contact.time_zone ?? "",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const active = policies.filter((policy) => policy.active);

  const save = async () => {
    const found: Record<string, string> = {};
    if (!first.trim()) found.first = "First Name is Required";
    else if (!NAME.test(first)) found.first = "Only [a-z 0-9 Space . ' - ] allowed";
    if (!last.trim()) found.last = "Last Name is Required";
    else if (!NAME.test(last)) found.last = "Only [a-z 0-9 Space . ' - ] allowed";
    if (!dob) found.dob = "Date of Birth is Required";
    else if (dob > todayIso()) found.dob = "Date of Birth cannot be after the Current Date";
    if (!gender) found.gender = "Gender is Required";
    const zip = zipError(address.postal_code);
    if (zip) found.zip = zip;
    setErrors(found);
    if (Object.keys(found).length) return;
    setBusy(true);
    try {
      if (canSaveContact) {
        await saveContact(tenant.id, contact.id, {
          ...inputOf(contact),
          first_name: first.trim(),
          middle_name: middle.trim(),
          last_name: last.trim(),
          dob,
          gender,
          address: address.line1,
          address2: address.line2,
          city: address.city,
          state: address.state,
          zip: address.postal_code,
          time_zone: address.timezone ?? "",
        });
      }
      if (canSaveOrder) {
        await saveCycleDetail(tenant.id, cycle.id, {
          ...order,
          diagnoses: diagnoses.map((code) => code.trim()).filter(Boolean),
        });
      }
      toast.success("Saved Successfully.");
      await refresh();
      if (editFlg) void navigate(managementPath(contact.id, cycle.id, "contactPatient/editFlg"));
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <details className="rs-panel" open>
        <summary>Patient Information</summary>
        <div className="rs-panel-body">
          <FormGrid>
            <TextField label="First Name:" required maxLength={50} value={first} error={errors.first} onChange={(event) => setFirst(event.target.value)} />
            <TextField label="MI" maxLength={20} value={middle} onChange={(event) => setMiddle(event.target.value)} />
            <TextField label="Last Name" required maxLength={50} value={last} error={errors.last} onChange={(event) => setLast(event.target.value)} />
            <DateField label="Date of Birth" required max={todayIso()} value={dob} error={errors.dob} onChange={(event) => setDob(event.target.value)} />
            <SelectField
              label="Gender"
              required
              placeholder="Select"
              options={choices(lists, "gender").length ? choices(lists, "gender") : [
                { value: "F", label: "Female" },
                { value: "M", label: "Male" },
                { value: "U", label: "Unknown" },
              ]}
              value={gender}
              error={errors.gender}
              onChange={(event) => setGender(event.target.value)}
            />
          </FormGrid>
          <AddressBlock value={address} onChange={setAddress} showTimezone timezoneOptions={choices(lists, "time_zone")} disabled={!canSaveContact} />
          {errors.zip ? (
            <p className="rs-error" role="alert">
              {errors.zip}
            </p>
          ) : null}

          <details className="rs-panel" open>
            <summary>Insurance Information</summary>
            <div className="rs-panel-body">
              {active.length ? (
                <DataGrid label="Insurance Information" columns={POLICY_COLUMNS} rows={active} rowKey={(row) => row.id} defaultPageSize={10} />
              ) : (
                <span className="rs-error">No Records Found.</span>
              )}
            </div>
          </details>
          <details className="rs-panel" open>
            <summary>Financial Responsibilities</summary>
            <div className="rs-panel-body">
              <FormGrid>
                <TextField
                  label="Patient Resp"
                  maxLength={40}
                  disabled={!canSaveOrder}
                  value={order.patient_resp ?? ""}
                  onChange={(event) => setOrderField({ patient_resp: event.target.value })}
                />
                <SelectField
                  label="Network"
                  placeholder="Select"
                  disabled={!canSaveOrder}
                  options={Object.entries(NETWORK).map(([value, label]) => ({ value, label }))}
                  value={order.network ?? ""}
                  onChange={(event) => setOrderField({ network: event.target.value as OrderDetailInput["network"] })}
                />
              </FormGrid>
            </div>
          </details>
        </div>
      </details>

      <details className="rs-panel">
        <summary>Order Information</summary>
        <div className="rs-panel-body">
          <FormGrid>
            <TextField label="Order Type" value={programs.orderType(cycle.program_id)} disabled readOnly />
            <TextField label="Workflow Status" value={workflowText(cycle.status)} disabled readOnly />
            <SelectField
              label="Order Owner"
              placeholder="Select"
              disabled={!canSaveOrder}
              options={members}
              value={order.owner_id ?? ""}
              onChange={(event) => setOrderField({ owner_id: event.target.value || null })}
            />
            <SelectField
              label="Assign To"
              placeholder="Select"
              disabled={!canSaveOrder}
              options={members}
              value={order.assignee_id ?? ""}
              onChange={(event) => setOrderField({ assignee_id: event.target.value || null })}
            />
            <TextField label="Branch" value={branchName(branches, cycle.branch_id)} disabled readOnly />
            <SelectField
              label="STAT"
              disabled={!canSaveOrder}
              options={STAT_OPTIONS}
              value={order.stat ? "yes" : "no"}
              onChange={(event) => setOrderField({ stat: event.target.value === "yes" })}
            />
            <DateField
              label="Billing/Setup Date"
              disabled={!canSaveOrder}
              value={order.billing_on ?? ""}
              onChange={(event) => setOrderField({ billing_on: event.target.value || null })}
            />
            <DateField label="Date Needed" value={cycle.due_on} disabled readOnly />
          </FormGrid>
          <h3 className="rs-section-title">Doctor Information (Fields will be disabled until the Ordering Doctor is selected)</h3>
          <FormGrid>
            <SelectField
              label="Ordering Doctor"
              placeholder="Select"
              disabled={!canSaveOrder}
              options={directory.doctorOptions}
              value={order.prescriber_id ?? ""}
              onChange={(event) => {
                const doctor = directory.doctors.find((person) => person.id === event.target.value);
                setOrderField({
                  prescriber_id: doctor?.id ?? null,
                  prescriber_name: doctor ? doctorName(doctor) : "",
                  prescriber_npi: doctor?.npi ?? "",
                });
              }}
            />
            <SelectField
              label="Primary/Rendering Provider"
              placeholder="Select"
              disabled={!canSaveOrder || !order.prescriber_id}
              options={directory.doctorOptions}
              value={order.rendering_id ?? ""}
              onChange={(event) => setOrderField({ rendering_id: event.target.value || null })}
            />
            <SelectField
              label="Facility"
              placeholder="Select"
              disabled={!canSaveOrder || !order.prescriber_id}
              options={directory.facilityOptions}
              value={order.facility_id ?? ""}
              onChange={(event) => setOrderField({ facility_id: event.target.value || null })}
            />
            <SelectField
              label="Primary Marketing"
              placeholder="Select"
              disabled={!canSaveOrder || !order.prescriber_id}
              options={members}
              value={order.marketing_id ?? ""}
              onChange={(event) => setOrderField({ marketing_id: event.target.value || null })}
            />
            <SelectField
              label="Secondary Marketing"
              placeholder="Select"
              disabled={!canSaveOrder || !order.prescriber_id}
              options={members.filter((member) => member.value !== order.marketing_id)}
              value={order.secondary_marketing_id ?? ""}
              onChange={(event) => setOrderField({ secondary_marketing_id: event.target.value || null })}
            />
            <SelectField
              label="Place of Service"
              placeholder="Select"
              disabled={!canSaveOrder || !order.prescriber_id}
              options={choices(lists, "place_of_service")}
              value={order.place_of_service ?? ""}
              onChange={(event) => setOrderField({ place_of_service: event.target.value })}
            />
          </FormGrid>
          <h3 className="rs-section-title">Diagnosis ICD-10 codes</h3>
          <FormGrid>
            {diagnoses.map((code, index) => (
              <TextField
                key={index}
                label={String(index + 1)}
                maxLength={8}
                disabled={!canSaveOrder}
                value={code}
                onChange={(event) => {
                  const next = [...diagnoses];
                  next[index] = event.target.value.toUpperCase();
                  setOrderField({ diagnoses: next });
                }}
              />
            ))}
          </FormGrid>
        </div>
      </details>

      <div className="rs-footer">
        <button type="button" className="cc-btn rs-btn-green" disabled={!canSave || busy} onClick={() => void save()}>
          {editFlg ? "Save & Continue" : "Save"}
        </button>
      </div>
    </div>
  );
}
