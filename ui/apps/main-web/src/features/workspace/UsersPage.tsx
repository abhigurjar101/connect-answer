import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { useToast } from "@connect/ui-web";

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
import { Loading } from "./Loading";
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
  const [loadError, setLoadError] = useState("");
  const [emailError, setEmailError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();

  useEffect(() => {
    if (!canManage) return undefined;
    let current = true;
    setPeople(null);
    setLoadError("");
    fetchPeople(tenant.id)
      .then((found) => {
        if (current) setPeople(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, canManage, attempt]);

  /** Runs one click and says how it went in a toast. A failure offers to run it again. */
  const run = async (
    action: () => Promise<People>,
    text: { done: string; failed: string },
  ): Promise<boolean> => {
    setBusy(true);
    try {
      setPeople(await action());
    } catch (caught) {
      toast.error(`${text.failed} ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void run(action, text),
      });
      return false;
    } finally {
      setBusy(false);
    }
    toast.success(text.done);
    return true;
  };

  const sendInvite = async (address: string, inviteRole: string) => {
    // The form keeps the address on failure, so the person can fix it.
    const sent = await run(() => invitePerson(tenant.id, { email: address, role: inviteRole }), {
      done: `Invitation sent to ${address}.`,
      failed: `The invitation to ${address} was not sent.`,
    });
    if (sent) setEmail((typed) => (typed.trim() === address ? "" : typed));
  };

  const invite = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!email.trim()) {
      setEmailError("Enter the person's email address.");
      return;
    }
    void sendInvite(email.trim(), role);
  };

  const remove = (member: Member) => {
    const who = member.full_name || member.email;
    if (!window.confirm(`Remove ${who} from ${tenant.name}? They lose access right away.`)) return;
    void run(() => removeMember(tenant.id, member.user_id), {
      done: `${who} was removed.`,
      failed: `${who} was not removed.`,
    });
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

      <h2>Members</h2>
      {people === null ? (
        <Loading what="Your users" error={loadError} onRetry={() => setAttempt((count) => count + 1)} />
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
                    onChange={(event) => {
                      const next = event.target.value;
                      const who = member.full_name || member.email;
                      const label = next === "admin" ? "Tenant Administrator" : "Member";
                      void run(() => changeMemberRole(tenant.id, member.user_id, next), {
                        done: `${who} is now a ${label}.`,
                        failed: `The role for ${who} was not changed.`,
                      });
                    }}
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
                      void run(() => resendInvitation(tenant.id, invitation.id), {
                        done: `A new link was sent to ${invitation.email}. The old link no longer works.`,
                        failed: `The invitation to ${invitation.email} was not resent.`,
                      })
                    }
                  >
                    Resend<span className="visually-hidden"> to {invitation.email}</span>
                  </button>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy}
                    onClick={() =>
                      void run(() => revokeInvitation(tenant.id, invitation.id), {
                        done: `The invitation to ${invitation.email} was revoked.`,
                        failed: `The invitation to ${invitation.email} was not revoked.`,
                      })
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
            error={emailError}
            onChange={(event) => {
              setEmailError("");
              setEmail(event.target.value);
            }}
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
