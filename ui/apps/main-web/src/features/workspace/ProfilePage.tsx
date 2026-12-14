import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { emptyAddress, fetchProfile, saveProfile, type ProfileInput } from "./api";
import { AddressFields, Field } from "./fields";
import { Loading } from "./Loading";
import { useWorkspace } from "../../app/WorkspaceContext";
import { OrganizationLook } from "../../app/uiMode/OrganizationLook";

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
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setLoaded(false);
    setLoadError("");
    fetchProfile(tenant.id)
      .then((found) => {
        if (!current) return;
        setValues({
          legal_name: found.legal_name,
          tax_id: found.tax_id,
          npi: found.npi,
          address: found.address ?? emptyAddress,
          go_live_date: found.go_live_date,
        });
        setComplete(found.complete);
        setMedical(found.medical);
        setLoaded(true);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  const set = (name: "legal_name" | "tax_id" | "npi") => (event: { target: { value: string } }) =>
    setValues((existing) => ({ ...existing, [name]: event.target.value }));

  const save = async (input: ProfileInput) => {
    setBusy(true);
    try {
      const saved = await saveProfile(tenant.id, input);
      setValues({
        legal_name: saved.legal_name,
        tax_id: saved.tax_id,
        npi: saved.npi,
        address: saved.address ?? emptyAddress,
        go_live_date: saved.go_live_date,
      });
      setComplete(saved.complete);
      if (saved.complete) {
        toast.success("Organization profile saved.");
        // The next thing to do is on the setup checklist, where this step now shows Done.
        void navigate("/app/setup");
        return;
      }
      toast.success(
        saved.medical
          ? "Organization profile draft saved. Add the legal name, Tax ID, and full address to complete this section."
          : "Organization profile draft saved. Add the business name and full address to complete this section.",
      );
    } catch (caught) {
      toast.error(`The organization profile was not saved. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void save(input),
      });
    } finally {
      setBusy(false);
    }
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void save(values);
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

      {loaded ? (
        <form className="ws-form" onSubmit={submit} noValidate>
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
          {canManage ? (
            <button type="submit" className="button" disabled={busy || !loaded}>
              {busy ? "Saving..." : "Save"}
            </button>
          ) : null}
        </form>
      ) : (
        <Loading
          what="Your organization profile"
          error={loadError}
          onRetry={() => setAttempt((count) => count + 1)}
        />
      )}
      {canManage ? <OrganizationLook /> : null}
    </section>
  );
}
