import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { fetchProfile, saveProfile, type ProfileInput } from "../../../../features/workspace/api";
import { AddressBlock, Card, DateField, EMPTY_ADDRESS, FormGrid, LoadState, TextField, useClassicAccess } from "../../../components";
import "../admin.css";
import { useAdminAction, useTenantId } from "../shared";

/**
 * The company the branch offices belong to (the old branch page's "Company" and its
 * company setup): legal name, Tax ID, NPI, address and go-live date, from the organization
 * profile. A business outside healthcare is not asked for a Tax ID or NPI.
 */
export function CompanyPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "profile", tenantId];
  const profile = useQuery({ queryKey: key, queryFn: () => fetchProfile(tenantId) });
  const [form, setForm] = useState<ProfileInput>({ legal_name: "", tax_id: "", npi: "", address: EMPTY_ADDRESS, go_live_date: null, phone: "", fax: "", email: "" });
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (profile.data) {
      const { legal_name, tax_id, npi, address, go_live_date, phone = "", fax = "", email = "" } = profile.data;
      setForm({ legal_name, tax_id, npi, address, go_live_date, phone, fax, email });
    }
  }, [profile.data]);
  const canChange = access.canWrite("organization.setup") || access.canManage;
  const medical = profile.data?.medical ?? true;

  const save = async () => {
    if (!form.legal_name.trim()) {
      setError("Company Name is Required");
      return;
    }
    setError(undefined);
    await action.run(() => saveProfile(tenantId, { ...form, legal_name: form.legal_name.trim() }), "Company updated successfully.", { refresh: [key] });
  };

  return (
    <div className="ca-admin-page">
      <LoadState loading={profile.isPending} error={profile.error} onRetry={() => void profile.refetch()}>
        <Card title="Company Information">
          <FormGrid>
            <TextField
              label="Company Name"
              required
              value={form.legal_name}
              error={error}
              disabled={!canChange}
              onChange={(event) => setForm({ ...form, legal_name: event.target.value })}
            />
            {medical ? (
              <>
                <TextField label="Tax ID" placeholder="xx-xxxxxxx" value={form.tax_id} disabled={!canChange} onChange={(event) => setForm({ ...form, tax_id: event.target.value })} />
                <TextField label="NPI" placeholder="xxxxxxxxxx" value={form.npi} disabled={!canChange} onChange={(event) => setForm({ ...form, npi: event.target.value })} />
              </>
            ) : null}
            <DateField
              label="Go Live Date"
              value={form.go_live_date ?? ""}
              disabled={!canChange}
              onChange={(event) => setForm({ ...form, go_live_date: event.target.value || null })}
            />
            <TextField label="Phone" placeholder="xxx-xxx-xxxx" value={form.phone ?? ""} disabled={!canChange} onChange={(event) => setForm({ ...form, phone: event.target.value })} />
            <TextField label="Fax" placeholder="xxx-xxx-xxxx" value={form.fax ?? ""} disabled={!canChange} onChange={(event) => setForm({ ...form, fax: event.target.value })} />
            <TextField label="Email" type="email" value={form.email ?? ""} disabled={!canChange} onChange={(event) => setForm({ ...form, email: event.target.value })} />
          </FormGrid>
        </Card>
        <Card title="Address">
          <AddressBlock value={form.address} onChange={(address) => setForm({ ...form, address })} disabled={!canChange} />
        </Card>
        {canChange ? (
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
              Save
            </button>
          </div>
        ) : null}
      </LoadState>
    </div>
  );
}
