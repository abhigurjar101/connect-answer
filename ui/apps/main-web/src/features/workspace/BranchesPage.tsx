import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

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
import { useWorkspace } from "../../app/WorkspaceContext";

const empty: BranchInput = { name: "", address: emptyAddress, phone: "", npi: "" };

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
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let current = true;
    setBranches(null);
    fetchBranches(tenant.id)
      .then((found) => {
        if (current) setBranches(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id]);

  const reset = () => {
    setValues(empty);
    setEditing(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!values.name.trim()) {
      setError("Enter a name for the branch.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (editing) {
        await updateBranch(tenant.id, editing, values);
        setNotice("Branch updated.");
      } else {
        await addBranch(tenant.id, values);
        setNotice("Branch added.");
      }
      reset();
      setBranches(await fetchBranches(tenant.id));
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (branch: Branch) => {
    if (!window.confirm(`Remove ${branch.name}?`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await deleteBranch(tenant.id, branch.id);
      if (editing === branch.id) reset();
      setBranches(await fetchBranches(tenant.id));
      setNotice("Branch removed.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel">
      <p className="ws-back">
        <Link to="/app/setup">← Back to setup</Link>
      </p>
      <h1>Branches &amp; locations</h1>
      <p className="lede">Add each office or facility your organization works from.</p>

      {branches === null ? (
        <p role="status">{error || "Loading branches..."}</p>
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
                      });
                      setNotice("");
                    }}
                  >
                    Edit<span className="visually-hidden"> {branch.name}</span>
                  </button>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() => void remove(branch)}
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
            onChange={(event) => setValues((existing) => ({ ...existing, name: event.target.value }))}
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
          {error && branches !== null ? (
            <p className="error" role="alert">
              {error}
            </p>
          ) : null}
          <p className="ws-notice" role="status">
            {notice}
          </p>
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
