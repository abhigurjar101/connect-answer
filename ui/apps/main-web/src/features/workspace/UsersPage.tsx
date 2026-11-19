import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import {
  changeMemberRole,
  fetchPeople,
  invitePerson,
  removeMember,
  resendInvitation,
  revokeInvitation,
  type Member,
  type People,
} from "./api";
import { Field } from "./fields";
import { useWorkspace } from "../../app/WorkspaceContext";

const invitationState: Record<string, string> = {
  pending: "Waiting for them to accept",
  expired: "Expired. Resend to renew it",
};

export function UsersPage() {
  const { tenant, canManage } = useWorkspace();
  const [people, setPeople] = useState<People | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!canManage) return undefined;
    let current = true;
    setPeople(null);
    fetchPeople(tenant.id)
      .then((found) => {
        if (current) setPeople(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, canManage]);

  const run = async (action: () => Promise<People>, done: string) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setPeople(await action());
      setNotice(done);
      return true;
    } catch (caught) {
      setError(messageOf(caught));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const invite = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!email.trim()) {
      setError("Enter the person's email address.");
      return;
    }
    const sent = await run(
      () => invitePerson(tenant.id, { email: email.trim(), role }),
      `Invitation sent to ${email.trim()}.`,
    );
    if (sent) setEmail("");
  };

  const remove = (member: Member) => {
    const who = member.full_name || member.email;
    if (!window.confirm(`Remove ${who} from ${tenant.name}? They lose access right away.`)) return;
    void run(() => removeMember(tenant.id, member.user_id), `${who} was removed.`);
  };

  if (!canManage) {
    return (
      <section className="panel">
        <p className="ws-back">
          <Link to="/app/setup">← Back to setup</Link>
        </p>
        <h1>Users &amp; permissions</h1>
        <p className="lede">Only a tenant administrator can see and manage users.</p>
      </section>
    );
  }

  return (
    <section className="panel">
      <p className="ws-back">
        <Link to="/app/setup">← Back to setup</Link>
      </p>
      <h1>Users &amp; permissions</h1>
      <p className="lede">
        Invite the people who work in {tenant.name}. A Tenant Administrator can change setup and
        manage users. A Member can use the workspace. Open a person&apos;s permissions to give
        them more than their role, or to deny something.
      </p>

      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
      <p className="ws-notice" role="status">
        {notice}
      </p>

      <h2>Members</h2>
      {people === null ? (
        <p role="status">Loading users...</p>
      ) : (
        <ul className="ws-list">
          {people.members.map((member) => (
            <li key={member.user_id}>
              <div>
                <strong>
                  {member.full_name || member.email}
                  {member.is_you ? " (you)" : ""}
                </strong>
                <p className="ws-muted">{member.email}</p>
              </div>
              {member.role === "owner" ? (
                <div className="ws-actions">
                  <span className="ws-chip">{member.role_label}</span>
                  <Link className="ws-link" to={`/app/users/${member.user_id}/permissions`}>
                    Permissions
                    <span className="visually-hidden"> for {member.full_name || member.email}</span>
                  </Link>
                </div>
              ) : (
                <div className="ws-actions">
                  <Link className="ws-link" to={`/app/users/${member.user_id}/permissions`}>
                    Permissions
                    <span className="visually-hidden"> for {member.full_name || member.email}</span>
                  </Link>
                  <label className="visually-hidden" htmlFor={`role-${member.user_id}`}>
                    Role for {member.full_name || member.email}
                  </label>
                  <select
                    id={`role-${member.user_id}`}
                    className="ws-select"
                    value={member.role}
                    disabled={busy}
                    onChange={(event) =>
                      void run(
                        () => changeMemberRole(tenant.id, member.user_id, event.target.value),
                        "Role updated.",
                      )
                    }
                  >
                    <option value="admin">Tenant Administrator</option>
                    <option value="member">Member</option>
                  </select>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() => remove(member)}
                  >
                    Remove<span className="visually-hidden"> {member.full_name || member.email}</span>
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {people && people.invitations.length > 0 ? (
        <>
          <h2>Open invitations</h2>
          <ul className="ws-list">
            {people.invitations.map((invitation) => (
              <li key={invitation.id}>
                <div>
                  <strong>{invitation.email}</strong>
                  <p className="ws-muted">
                    {invitation.role_label} · {invitationState[invitation.state] ?? invitation.state}
                  </p>
                </div>
                <div className="ws-actions">
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => resendInvitation(tenant.id, invitation.id),
                        `A new link was sent to ${invitation.email}. The old link no longer works.`,
                      )
                    }
                  >
                    Resend<span className="visually-hidden"> to {invitation.email}</span>
                  </button>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => revokeInvitation(tenant.id, invitation.id),
                        `The invitation to ${invitation.email} was revoked.`,
                      )
                    }
                  >
                    Revoke<span className="visually-hidden"> {invitation.email}</span>
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <form className="ws-form" onSubmit={invite} noValidate>
        <h2>Invite someone</h2>
        <div className="ws-row">
          <Field
            id="invite-email"
            type="email"
            label="Email address"
            autoComplete="off"
            inputMode="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <div className="ws-field">
            <label htmlFor="invite-role">Role</label>
            <select
              id="invite-role"
              className="ws-select"
              value={role}
              onChange={(event) => setRole(event.target.value)}
            >
              <option value="member">Member</option>
              <option value="admin">Tenant Administrator</option>
            </select>
          </div>
        </div>
        <p className="ws-muted">
          They get an email with a link that works once and lasts 7 days.
        </p>
        <div className="ws-actions">
          <button type="submit" className="button" disabled={busy}>
            {busy ? "Working..." : "Send invitation"}
          </button>
        </div>
      </form>
    </section>
  );
}
