import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { messageOf } from "../../lib/api";
import {
  fetchOrganizationTypes,
  formatWhen,
  inviteOrganization,
  listOrganizationInvitations,
  resendOrganizationInvitation,
  revokeOrganizationInvitation,
  type OrganizationInvitation,
  type OrganizationType,
  type Page,
} from "./api";
import { EnterpriseDataGrid, type Column, type PageState } from "@connect/data-grid";
import { ReasonDialog } from "./ReasonDialog";
import { useStaff } from "../../app/staffAuth";

const stateText: Record<string, string> = {
  pending: "Waiting to register",
  expired: "Expired",
  accepted: "Registered",
  revoked: "Revoked",
};

const stateTones: Record<string, string> = {
  pending: "progress",
  expired: "attention",
  accepted: "done",
  revoked: "off",
};

const empty = { email: "", organization_name: "", organization_type: "", reason: "" };

export function OrganizationInvitationsPage() {
  const { call, can } = useStaff();
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [data, setData] = useState<Page<OrganizationInvitation> | null>(null);
  const [types, setTypes] = useState<OrganizationType[]>([]);
  const [values, setValues] = useState(empty);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [formError, setFormError] = useState("");
  const [notice, setNotice] = useState("");
  const [revoking, setRevoking] = useState<OrganizationInvitation | null>(null);
  const [revokeError, setRevokeError] = useState("");
  const mayInvite = can("tenants.invite");

  const load = useCallback(
    () =>
      listOrganizationInvitations(call, {
        limit: paging.pageSize,
        offset: paging.page * paging.pageSize,
      }),
    [call, paging],
  );

  useEffect(() => {
    let current = true;
    setError("");
    load()
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [load]);

  useEffect(() => {
    let current = true;
    fetchOrganizationTypes()
      .then((found) => {
        if (current) setTypes(found);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, []);

  /** Runs a change, then reloads the page of the table the person is on. */
  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setNotice("");
    try {
      await action();
      setData(await load());
      setNotice(done);
      return "";
    } catch (caught) {
      return messageOf(caught);
    } finally {
      setBusy(false);
    }
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!values.email.trim() || !values.organization_name.trim() || !values.organization_type) {
      setFormError("Enter the organization name, its type, and the administrator's email.");
      return;
    }
    if (values.reason.trim().length < 5) {
      setFormError("Give a reason of at least a few words.");
      return;
    }
    const problem = await run(
      () => inviteOrganization(call, values),
      `Invitation sent to ${values.email.trim()}.`,
    );
    setFormError(problem);
    if (!problem) setValues(empty);
  };

  const set = (name: keyof typeof empty) => (event: { target: { value: string } }) =>
    setValues((existing) => ({ ...existing, [name]: event.target.value }));

  const columns: Column<OrganizationInvitation>[] = [
    {
      key: "name",
      header: "Organization",
      render: (item) => <strong>{item.organization_name}</strong>,
    },
    { key: "email", header: "Administrator", render: (item) => item.email },
    {
      key: "state",
      header: "Status",
      render: (item) => (
        <span className="ad-chip" data-tone={stateTones[item.state]}>
          {stateText[item.state] ?? item.state}
        </span>
      ),
    },
    { key: "sent", header: "Sent", render: (item) => formatWhen(item.created_at) },
    {
      key: "actions",
      header: "Actions",
      align: "end",
      render: (item) =>
        mayInvite && (item.state === "pending" || item.state === "expired") ? (
          <>
            <button
              type="button"
              className="ad-link"
              disabled={busy}
              onClick={() =>
                void run(
                  () => resendOrganizationInvitation(call, item.id),
                  `A new link was sent to ${item.email}. The old link no longer works.`,
                ).then(setError)
              }
            >
              Resend<span className="visually-hidden"> to {item.email}</span>
            </button>
            <button
              type="button"
              className="ad-link"
              disabled={busy}
              onClick={() => {
                setRevokeError("");
                setRevoking(item);
              }}
            >
              Revoke<span className="visually-hidden"> {item.email}</span>
            </button>
          </>
        ) : null,
    },
  ];

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Invitations</h1>
          <p className="ad-sub">
            Send someone a link to register their organization. The link proves their email
            address, so they skip email verification.
          </p>
        </div>
      </div>

      <p className="ad-notice" role="status">
        {notice}
      </p>

      <div className="ad-card ad-card-pad">
        <h2>Invite an organization</h2>
        {mayInvite ? (
          <form onSubmit={submit} noValidate>
            <div className="ad-form">
              <div className="ad-field">
                <label htmlFor="org-invite-name">Organization name</label>
                <input
                  id="org-invite-name"
                  type="text"
                  value={values.organization_name}
                  onChange={set("organization_name")}
                />
              </div>
              <div className="ad-field">
                <label htmlFor="org-invite-type">Organization type</label>
                <select
                  id="org-invite-type"
                  value={values.organization_type}
                  onChange={set("organization_type")}
                >
                  <option value="" disabled>
                    Choose a type
                  </option>
                  {types.map((type) => (
                    <option key={type.value} value={type.value}>
                      {type.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="ad-field">
                <label htmlFor="org-invite-email">Administrator's email</label>
                <input
                  id="org-invite-email"
                  type="email"
                  inputMode="email"
                  autoComplete="off"
                  value={values.email}
                  onChange={set("email")}
                />
              </div>
              <div className="ad-field">
                <label htmlFor="org-invite-reason">Reason (for the audit log)</label>
                <input
                  id="org-invite-reason"
                  type="text"
                  maxLength={500}
                  value={values.reason}
                  onChange={set("reason")}
                />
              </div>
              <button type="submit" className="ad-button" disabled={busy}>
                {busy ? "Working..." : "Send invitation"}
              </button>
            </div>
            {formError ? (
              <p className="ad-error ad-form-error" role="alert">
                {formError}
              </p>
            ) : null}
          </form>
        ) : (
          <p className="ad-muted">Your role can see invitations but not send them.</p>
        )}
      </div>

      <div className="ad-card">
        <div className="ad-card-head">
          <h2>Sent invitations</h2>
        </div>
        <EnterpriseDataGrid
          caption="Sent invitations"
          columns={columns}
          rows={data ? data.items : null}
          rowKey={(item) => item.id}
          total={data?.total ?? 0}
          paging={paging}
          onPaging={setPaging}
          error={error}
          empty="No invitations yet."
        />
      </div>

      <ReasonDialog
        title={revoking ? `Revoke the invitation to ${revoking.email}?` : null}
        note="Their link stops working. Your reason stays in the audit log."
        confirmLabel="Revoke invitation"
        busy={busy}
        error={revokeError}
        onCancel={() => setRevoking(null)}
        onConfirm={(reason) => {
          if (!revoking) return;
          const item = revoking;
          void run(
            () => revokeOrganizationInvitation(call, item.id, reason),
            `The invitation to ${item.email} was revoked.`,
          ).then((problem) => {
            setRevokeError(problem);
            if (!problem) setRevoking(null);
          });
        }}
      />
    </>
  );
}
