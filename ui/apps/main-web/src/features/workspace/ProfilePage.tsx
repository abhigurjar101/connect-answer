import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { messageOf } from "../../lib/api";
import { emptyAddress, fetchProfile, saveProfile, type ProfileInput } from "./api";
import { AddressFields, Field } from "./fields";
import { useWorkspace } from "../../app/WorkspaceContext";

const empty: ProfileInput = {
  legal_name: "",
  tax_id: "",
  npi: "",
  address: emptyAddress,
  go_live_date: null,
};

export function ProfilePage() {
  const { tenant, canManage } = useWorkspace();
  const navigate = useNavigate();
  const [values, setValues] = useState<ProfileInput>(empty);
  const [loaded, setLoaded] = useState(false);
  const [complete, setComplete] = useState(false);
  // Only a medical organization is asked for a Tax ID and an NPI.
  const [medical, setMedical] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    setLoaded(false);
    fetchProfile(tenant.id)
      .then((found) => {
        if (!current) return;
        setValues({
          legal_name: found.legal_name,
          tax_id: found.tax_id,
          npi: found.npi,
          address: found.address,
          go_live_date: found.go_live_date,
        });
        setComplete(found.complete);
        setMedical(found.medical);
        setLoaded(true);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id]);

  const set = (name: "legal_name" | "tax_id" | "npi") => (event: { target: { value: string } }) =>
    setValues((existing) => ({ ...existing, [name]: event.target.value }));

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setNotice("");
    setError("");
    try {
      const saved = await saveProfile(tenant.id, values);
      setValues({
        legal_name: saved.legal_name,
        tax_id: saved.tax_id,
        npi: saved.npi,
        address: saved.address,
        go_live_date: saved.go_live_date,
      });
      setComplete(saved.complete);
      if (saved.complete) {
        // The next thing to do is on the setup checklist, where this step now shows Done.
        void navigate("/app/setup");
        return;
      }
      setNotice(
        saved.medical
            ? "Draft saved. Add the legal name, Tax ID, and full address to complete this section."
            : "Draft saved. Add the business name and full address to complete this section.",
      );
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const locked = !canManage || !loaded;
  return (
    <section className="panel">
      <p className="ws-back">
        <Link to="/app/setup">← Back to setup</Link>
      </p>
      <h1>Organization profile</h1>
      <p className="lede">
        {complete
          ? "This section is complete. You can still change it."
          : "Save as you go. Nothing here has to be finished in one sitting."}
        {canManage ? "" : " Only a tenant administrator can change it."}
      </p>

      {/* Typing clears an old message, so a message on screen is always about the last save. */}
      <form className="ws-form" onSubmit={submit} onChange={() => setNotice("")} noValidate>
        <Field
          id="profile-legal-name"
          label={medical ? "Legal business name" : "Business name"}
          autoComplete="organization"
          value={values.legal_name}
          onChange={set("legal_name")}
          disabled={locked}
        />
        {medical ? (
        <div className="ws-row">
          <Field
            id="profile-tax-id"
            label="Tax ID (EIN)"
            placeholder="12-3456789"
            inputMode="numeric"
            hint="Nine digits."
            value={values.tax_id}
            onChange={set("tax_id")}
            disabled={locked}
          />
          <Field
            id="profile-npi"
            label="NPI (optional)"
            placeholder="10 digits"
            inputMode="numeric"
            hint="Your organization's National Provider Identifier, if it has one."
            value={values.npi}
            onChange={set("npi")}
            disabled={locked}
          />
        </div>
        ) : null}
        <AddressFields
          idPrefix="profile"
          value={values.address}
          onChange={(address) => setValues((existing) => ({ ...existing, address }))}
          disabled={locked}
        />
        <Field
          id="profile-go-live"
          type="date"
          label="Anticipated go-live date (optional)"
          value={values.go_live_date ?? ""}
          onChange={(event) =>
            setValues((existing) => ({ ...existing, go_live_date: event.target.value || null }))
          }
          disabled={locked}
        />
        <p className="ws-muted">Please don&apos;t enter patient information anywhere on this page.</p>
        {error ? (
          <p className="error" role="alert">
            {error}
          </p>
        ) : null}
        <p className="ws-notice" role="status">
          {notice}
        </p>
        {canManage ? (
          <button type="submit" className="button" disabled={busy || !loaded}>
            {busy ? "Saving..." : "Save"}
          </button>
        ) : null}
      </form>
    </section>
  );
}
