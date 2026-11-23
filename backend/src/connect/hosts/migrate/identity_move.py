"""`connect-migrate identity-move`: copy people from the control plane into tenant databases.

Decisions D23, D30, D34. Run once per environment after `control-plane` (cp_0004) and
`fleet` (t_0003); it is safe to run again (every insert skips rows already there).

- Each membership becomes, in that organization's database, an `app_user` with the same id,
  email, name and verification state, its password hash, and a `user_role`. A person in
  several organizations gets one account in each (D30), all with the same password at first.
- Open invitations to join an organization move to its `tenant_invitation`.
- An owner who signed up and never verified (their organization is still
  `pending_verification`, so it has no database) becomes a `pending_registration` (D34); they
  ask for a new verification link.

Sessions do not move: people sign in again through the BFF. The control-plane copies stay
until a later revision drops them, so the move can be repeated or checked.
"""

from __future__ import annotations

from sqlalchemy import Connection, create_engine, pool, text

from connect.modules.tenants.infrastructure.fleet import Fleet
from connect.platform.tenancy.context import apply_session_context_sync

_PEOPLE = """
SELECT u.id, u.email, u.full_name, u.phone, u.status, u.email_verified_at, u.created_at,
       u.updated_at, u.terms_version, u.terms_accepted_at, c.password_hash, c.updated_at AS
       credential_updated_at, m.id AS membership_id, m.role, m.created_at AS joined_at
FROM tenant_memberships m
JOIN users u ON u.id = m.user_id
LEFT JOIN user_credentials c ON c.user_id = u.id
WHERE m.tenant_id = :tenant
"""

_INVITATIONS = """
SELECT id, tenant_id, email, role, token_hash, invited_by, created_at, expires_at
FROM tenant_invitations
WHERE tenant_id = :tenant AND accepted_at IS NULL AND revoked_at IS NULL
"""

_UNVERIFIED_OWNERS = """
SELECT u.id, m.tenant_id, u.email, u.full_name, u.phone, c.password_hash, u.terms_version,
       coalesce(u.terms_accepted_at, u.created_at) AS terms_accepted_at, u.created_at
FROM tenant_memberships m
JOIN users u ON u.id = m.user_id
JOIN user_credentials c ON c.user_id = u.id
JOIN tenants t ON t.id = m.tenant_id
WHERE m.role = 'owner' AND t.lifecycle_status = 'pending_verification'
"""


def _copy_tenant(control: Connection, target: Connection, tenant_id: object) -> tuple[int, int]:
    people = 0
    for row in control.execute(text(_PEOPLE), {"tenant": tenant_id}).mappings():
        target.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, phone, status, email_verified_at,"
                " created_at, updated_at, terms_version, terms_accepted_at) VALUES (:id, :email,"
                " :full_name, :phone, :status, :email_verified_at, :created_at, :updated_at,"
                " :terms_version, :terms_accepted_at) ON CONFLICT DO NOTHING"
            ),
            dict(row),
        )
        if row["password_hash"] is not None:
            target.execute(
                text(
                    "INSERT INTO user_credential (user_id, password_hash, updated_at)"
                    " VALUES (:id, :password_hash, :credential_updated_at) ON CONFLICT DO NOTHING"
                ),
                dict(row),
            )
        target.execute(
            text(
                "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                " VALUES (:membership_id, :tenant, :id, :role, :joined_at) ON CONFLICT DO NOTHING"
            ),
            {**dict(row), "tenant": tenant_id},
        )
        people += 1
    invitations = 0
    for row in control.execute(text(_INVITATIONS), {"tenant": tenant_id}).mappings():
        target.execute(
            text(
                "INSERT INTO tenant_invitation (id, tenant_id, email, role, token_hash,"
                " invited_by, created_at, expires_at) VALUES (:id, :tenant_id, :email, :role,"
                " :token_hash, :invited_by, :created_at, :expires_at) ON CONFLICT DO NOTHING"
            ),
            dict(row),
        )
        invitations += 1
    return people, invitations


def move_identity(fleet: Fleet) -> dict[str, int]:
    """Copy every organization's people. Returns counts for the operator."""
    totals = {"organizations": 0, "people": 0, "invitations": 0, "pending": 0}
    session = fleet.staff_session()
    try:
        apply_session_context_sync(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        control = session.connection()
        tenants = control.execute(
            text("SELECT id, key FROM tenants WHERE status = 'active' ORDER BY key")
        ).all()
        for tenant in tenants:
            engine = create_engine(fleet.role_url(tenant.key, "migrate"), poolclass=pool.NullPool)
            try:
                with engine.begin() as target:
                    people, invitations = _copy_tenant(control, target, tenant.id)
            finally:
                engine.dispose()
            totals["organizations"] += 1
            totals["people"] += people
            totals["invitations"] += invitations
            print(f"{tenant.key}: {people} people, {invitations} open invitations")
        for row in control.execute(text(_UNVERIFIED_OWNERS)).mappings():
            control.execute(
                text(
                    "INSERT INTO pending_registration (id, tenant_id, email, full_name, phone,"
                    " password_hash, terms_version, terms_accepted_at, created_at) VALUES (:id,"
                    " :tenant_id, :email, :full_name, :phone, :password_hash, :terms_version,"
                    " :terms_accepted_at, :created_at) ON CONFLICT DO NOTHING"
                ),
                dict(row),
            )
            totals["pending"] += 1
        session.commit()
    finally:
        session.close()
    return totals
