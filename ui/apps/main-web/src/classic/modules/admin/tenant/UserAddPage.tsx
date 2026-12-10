import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { emptyStaffProfile, fetchRoles, invitePerson, type StaffProfile } from "../../../../features/workspace/api";
import { roleChoices } from "../../../../features/workspace/people";
import { Card, Checkbox, FormGrid, SelectField, TextArea, TextField } from "../../../components";
import "../admin.css";
import { ADMIN_BASE, useAdminAction, useTenantId } from "../shared";
import { useStaffProfileOptions } from "./staffProfileParts";
import { usersKey } from "./UsersPage";
import { ZONE_OPTIONS } from "./zones";

/**
 * The old "Add User" page. The new platform adds a person by invitation: the work profile
 * filled here is kept with the invitation and becomes theirs when they accept. They choose
 * their own password when they accept, so no password is set here.
 */
export function UserAddPage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const action = useAdminAction();
  const roles = useQuery({ queryKey: ["classic", "admin", "roles", tenantId], queryFn: () => fetchRoles(tenantId) });
  const options = useStaffProfileOptions(tenantId, { full: true });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const [profile, setProfile] = useState<StaffProfile>(emptyStaffProfile);
  const [errors, setErrors] = useState<{ email?: string; phone?: string }>({});
  const back = () => navigate(`${ADMIN_BASE}/users`);
  const set = <K extends keyof StaffProfile>(key: K) => (value: StaffProfile[K]) => setProfile((before) => ({ ...before, [key]: value }));
  const text = (key: keyof StaffProfile, label: string) => (
    <TextField label={label} value={String(profile[key] ?? "")} onChange={(event) => set(key)(event.target.value as never)} />
  );
  const pick = (key: keyof StaffProfile, label: string, list: { value: string; label: string }[], nullable = false) => (
    <SelectField
      label={label}
      placeholder="Select"
      value={String(profile[key] ?? "")}
      options={list}
      onChange={(event) => set(key)((nullable ? event.target.value || null : event.target.value) as never)}
    />
  );

  const save = async () => {
    const found: typeof errors = {};
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())) found.email = "Enter a valid email";
    if (profile.phone && !/^\D*1?\D*(\d\D*){10}$/.test(profile.phone)) found.phone = "Enter a 10 digit phone number";
    setErrors(found);
    if (Object.keys(found).length) return;
    await action.run(() => invitePerson(tenantId, { email: email.trim(), role, profile }), "User invited successfully.", {
      refresh: [usersKey(tenantId)],
      after: back,
    });
  };

  return (
    <div className="ca-admin-page">
      <div className="cc-alert" data-tone="info">
        The person is sent an invitation email and sets their own password when they accept.
      </div>
      <Card title="Personal Information">
        <FormGrid>
          {text("first_name", "First Name")}
          {text("last_name", "Last Name")}
          <TextField label="Email" required value={email} error={errors.email} onChange={(event) => setEmail(event.target.value)} />
          <TextField label="Phone" placeholder="xxx-xxx-xxxx" value={profile.phone} error={errors.phone} onChange={(event) => set("phone")(event.target.value)} />
          {pick("branch_id", "Branch Office", options.branches, true)}
          {pick("time_zone", "Timezone", ZONE_OPTIONS)}
          {text("non_calendar_legacy_id", "Non Calendar Resource Legacy ID")}
          {pick("booking_type", "Appointment Booking Type", options.bookingTypes)}
          {pick("team_type", "Team Type", options.teamTypes)}
          {pick("user_type", "User Type", options.userTypes)}
          <SelectField label="Role" required options={roleChoices(roles.data ?? [])} value={role} onChange={(event) => setRole(event.target.value)} />
          {pick("physician_id", "Physician", options.physicians, true)}
          {text("legacy_technician_no", "Legacy Technician No")}
          {pick("facility_id", "Facility", options.facilities, true)}
          {pick("payer_id", "Insurance", options.payers)}
          {text("legacy_sales_id", "Legacy Sales ID")}
          {pick("technician_type", "Technician Type", options.technicianTypes)}
          {pick("skill_set", "Skill Set", options.skillSets)}
          {pick("warehouse_id", "Warehouse", options.warehouses, true)}
          {pick("vehicle_id", "Vehicle", options.vehicles, true)}
          {pick("order_group_type", "Order Group Type", options.orderGroupTypes)}
          <Checkbox
            label="Facility Level Access"
            checked={profile.facility_level_access}
            onChange={(event) => set("facility_level_access")(event.target.checked)}
          />
        </FormGrid>
        <TextArea label="Notes" value={profile.notes} onChange={(event) => set("notes")(event.target.value)} />
        <FormGrid>
          <TextField label="User Name" value={email} readOnly hint="The email is the user name." />
          <TextField label="Password" type="password" disabled hint="Set by the person when they accept the invitation." />
        </FormGrid>
      </Card>
      <div className="ca-admin-actions">
        <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
          Save
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={back}>
          Cancel
        </button>
      </div>
    </div>
  );
}
