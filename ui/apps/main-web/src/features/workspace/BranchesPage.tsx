import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import {
  addBranch,
  deleteBranch,
  emptyAddress,
  fetchBranches,
  updateBranch,
  type Branch,
  type BranchInput,
  fetchProfile,
} from "./api";
import { AddressFields, Field, formatAddress } from "./fields";
import { Loading } from "./Loading";
import { useWorkspace } from "../../app/WorkspaceContext";

const empty: BranchInput = {
  name: "",
  address: emptyAddress,
  phone: "",
  npi: "",
  ptan: "",
  taxonomy_code: "",
  time_zone: "",
  default_billing: false,
};

export function BranchesPage() {
  const { tenant, canManage } = useWorkspace();
  // Only a medical organization has an NPI to give for a branch.
  const [medical, setMedical] = useState(false);
  useEffect(() => {
    let current = true;
    fetchProfile(tenant.id)
      .then((found) => {
        if (current) setMedical(found.medical);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [tenant.id]);
  const [branches, setBranches] = useState<Branch[] | null>(null);
  const [values, setValues] = useState<BranchInput>(empty);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [nameError, setNameError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setBranches(null);
    setLoadError("");
    fetchBranches(tenant.id)
      .then((found) => {
        if (current) setBranches(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  const reload = () => setAttempt((count) => count + 1);

  const refresh = () => {
    fetchBranches(tenant.id)
      .then(setBranches)
      .catch((caught: unknown) =>
        toast.error(`The branch list didn't refresh. ${messageOf(caught)}`, {
          label: "Try again",
          run: refresh,
        }),
      );
  };

  const reset = () => {
    setValues(empty);
    setEditing(null);
    setNameError("");
  };

  const save = async (input: BranchInput, branchId: string | null) => {
    const name = input.name.trim();
    setBusy(true);
    try {
      if (branchId) await updateBranch(tenant.id, branchId, input);
      else await addBranch(tenant.id, input);
    } catch (caught) {
      toast.error(
        `Branch ${name} was not ${branchId ? "saved" : "added"}. ${messageOf(caught)}`,
        { label: "Try again", run: () => void save(input, branchId) },
      );
      return;
    } finally {
      setBusy(false);
    }
    toast.success(`Branch ${name} ${branchId ? "saved" : "added"}.`);
    reset();
    refresh();
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!values.name.trim()) {
      setNameError("Enter a name for the branch.");
      return;
    }
    void save(values, editing);
  };

  const removeNow = async (branch: Branch) => {
    setBusy(true);
    try {
      await deleteBranch(tenant.id, branch.id);
    } catch (caught) {
      toast.error(`Branch ${branch.name} was not removed. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void removeNow(branch),
      });
      return;
    } finally {
      setBusy(false);
    }
    toast.success(`Branch ${branch.name} removed.`);
    if (editing === branch.id) reset();
    refresh();
  };

  const remove = (branch: Branch) => {
    if (!window.confirm(`Remove ${branch.name}?`)) return;
    void removeNow(branch);
  };

  return (
    <section className="panel">
      <p className="ws-back">
        <Link to="/app/setup">← Back to setup</Link>
      </p>
      <h1>Branches &amp; locations</h1>
      <p className="lede">Add each office or facility your organization works from.</p>

      {branches === null ? (
        <Loading what="Your branches" error={loadError} onRetry={reload} />
      ) : branches.length === 0 ? (
        <p className="ws-muted">No branches yet.</p>
      ) : (
        <ul className="ws-list">
          {branches.map((branch) => (
            <li key={branch.id}>
              <div>
                <strong>{branch.name}</strong>
                <p className="ws-muted">
                  {formatAddress(branch.address) || "No address yet"}
                  {branch.phone ? ` · ${branch.phone}` : ""}
                  {branch.npi ? ` · NPI ${branch.npi}` : ""}
                </p>
              </div>
              {canManage ? (
                <div className="ws-actions">
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() => {
                      setEditing(branch.id);
                      setValues({
                        name: branch.name,
                        address: branch.address,
                        phone: branch.phone,
                        npi: branch.npi,
                        ptan: branch.ptan,
                        taxonomy_code: branch.taxonomy_code,
                        time_zone: branch.time_zone,
                        default_billing: branch.default_billing,
                      });
                      setNameError("");
                    }}
                  >
                    Edit<span className="visually-hidden"> {branch.name}</span>
                  </button>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() => remove(branch)}
                  >
                    Remove<span className="visually-hidden"> {branch.name}</span>
                  </button>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {canManage ? (
        <form className="ws-form" onSubmit={submit} noValidate>
          <h2>{editing ? "Edit branch" : "Add a branch"}</h2>
          <Field
            id="branch-name"
            label="Branch name"
            value={values.name}
            error={nameError}
            onChange={(event) => {
              setNameError("");
              setValues((existing) => ({ ...existing, name: event.target.value }));
            }}
          />
          <AddressFields
            idPrefix="branch"
            value={values.address}
            onChange={(address) => setValues((existing) => ({ ...existing, address }))}
          />
          <div className="ws-row">
            <Field
              id="branch-phone"
              type="tel"
              label="Phone (optional)"
              autoComplete="tel"
              inputMode="tel"
              value={values.phone}
              onChange={(event) =>
                setValues((existing) => ({ ...existing, phone: event.target.value }))
              }
            />
            {medical ? (
              <Field
                id="branch-npi"
                label="Branch NPI (optional)"
                inputMode="numeric"
                value={values.npi}
                onChange={(event) =>
                  setValues((existing) => ({ ...existing, npi: event.target.value }))
                }
              />
            ) : null}
          </div>
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy}>
              {busy ? "Saving..." : editing ? "Save changes" : "Add branch"}
            </button>
            {editing ? (
              <button type="button" className="button button-secondary" onClick={reset}>
                Cancel
              </button>
            ) : null}
          </div>
        </form>
      ) : null}
    </section>
  );
}
