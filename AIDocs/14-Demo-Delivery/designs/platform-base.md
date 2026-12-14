# G2 design: platform base and staff access

Thread G2 of the [kickoff plan](../2026-12-14-kickoff-two-days.html). Red lane (platform/auth, platform/security, platform/persistence, platform/config). Five pull requests, in this order; (a) and (b) merge Monday evening because Kashyap's K1 schema builds on them.

## (a) UUIDv7 ids

`platform/common/ids.py` `new_id()` returns `uuid.uuid7()` (standard library from Python 3.14, which `pyproject.toml` already requires). 162 files call `new_id()` and change with no edits.

Not changed: the 91 direct `uuid4()` calls. Most are tokens, nonces and correlation ids, where random is right. K1's new tables use `new_id()`.

**Acceptance.** Given two ids made one after the other, when compared, the later one sorts higher. Given any id, its version is 7.

## (b) Concurrency token and 409

A mixin in `platform/persistence/concurrency.py`:

```python
class Versioned:
    concurrency_token: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    __mapper_args__ = {"version_id_col": concurrency_token, "version_id_generator": lambda _: new_id()}
```

- SQLAlchemy adds `WHERE concurrency_token = :old` to every UPDATE and DELETE, and sets a new token on each write.
- `expect_token(row, token)` raises `ConflictError("someone else changed this; reload")` when the token the browser sent is not the row's token. Routes call it before changing a row.
- The API error handler maps `StaleDataError` (two writers in the same instant) to the same 409 envelope, code `conflict`.
- The mixin goes on no existing table in this PR. K1 adds it to the tables it designs. `jobs/admin.py`'s own text token stays as it is.

**Acceptance.** Given a row with token T, when a client saves with T, then it succeeds and the token changes. When a second client then saves with T, it gets 409 `conflict` and the row is unchanged. When two sessions update the same row concurrently, one of them gets 409, never a lost update.

## (c) Tenant time zone for business dates

`platform/common/time.py` gains:

- `business_today(tz: str, *, now: datetime | None = None) -> date`
- `business_date(at: datetime, tz: str) -> date`

Both use `zoneinfo.ZoneInfo`. An empty or unknown zone raises `ValidationError`; there is no silent fallback to UTC. A tenant's zone comes from its organization record (`organization.time_zone`), with the branch zone where one is set.

This PR adds the helper and its tests only. The 189 `date.today()`, `datetime.now()` and `.date()` uses in modules are listed in the PR as follow-up. The plan's intake and eligibility dates (`received_at`, `due_at`) use the helper from K1 onward.

**Acceptance.** Given 23:30 on 31 Dec in New York (04:30 UTC on 1 Jan), the business date is 31 Dec. Given no zone, the call is refused.

## (d) Staff reach a tenant only through an approved support-access grant

Today `Principal.allows_tenant` returns true for every staff member, and `require_permission` and `require_module` skip staff completely (code review 2026-12-12: Critical).

Support access already exists: `modules/tenants/domain/support_access.py`, table `support_access_grants`. It records the staff member, the reason and the hours; the organization's administrator approves; the access expires; and every step is an append-only event. So **no new table** is needed:

1. **Load the grants.** `get_principal` loads the approved, unexpired grants of a staff member with one control-plane query, and sets `tenant_ids` from them.
2. **Same check for everyone.** `allows_tenant` becomes `tenant_id in self.tenant_ids` for every kind, so the 130 existing `require_tenant_access` calls start protecting tenant data without edits.
3. **Staff use the grant's permissions.** `require_permission` and `require_module` stop skipping staff. A staff member with a grant has the permissions of the tenant's Administrator role, with no `deny` rows (**decision for you**: Administrator, or read-only by default).
4. **Audit.** Each request a staff member makes under a grant adds a `used` event to that grant: the grant id, method, route template (`/tenants/{tenant_id}/orders/{order_id}`, never the filled-in path), request id and time. It carries no PHI and no query string.
5. **Platform administration is unchanged.** It stays on Entra roles with `require_staff`: the tenant list, client set-up, lifecycle, and support-access requests themselves. Before the PR, Claude lists every staff route that calls `require_tenant_access` and sorts each into "tenant data: needs a grant" or "platform administration: Entra role". You review that list.

**Risk.** Staff portal screens that open tenant data will return 403 until a grant exists. For the demo, Ghanshyam creates a standing approval (pre-approval) on the demo tenant.

**Acceptance.**

- Given a staff member with no grant, when they call a tenant data route, they get 403.
- Given an approved grant, when they call the route, it succeeds and adds a `used` event.
- Given an expired or revoked grant, they get 403.
- Given a grant for tenant A, a call for tenant B gets 403.
- A staff member can still create the request for a grant.

## (e) Hydra audience mandatory outside local

`Settings` adds a validator: when `hydra_public_url` is set and `env != "local"`, an empty `hydra_audience` is a startup error. A token without the audience is already refused by `HydraTokenVerifier`; this stops a deployment that would accept tokens for any audience.

**Acceptance.** Given `CONNECT_ENV=stage`, a Hydra URL and no audience, settings refuse to load. In `local`, they load.

## Tests first

The `test-author` agent writes invariant scenarios from the acceptance criteria above:

- `backend/tests/invariants/test_staff_tenant_access.py` for (d)
- `test_concurrency_token.py` for (b)

They are written before any implementation. Database tests run with `scripts/setup/test-db.ps1 start` and their own `CONNECT_TEST_DB_PREFIX`.

## Decisions needed before code

1. **Staff permissions under a grant**: the Administrator role's permissions (recommended for the demo), or read-only by default with write as a separate grant type later.
2. **Audit granularity**: one `used` event per request (recommended; the volume is small), or one per grant per route per hour.
3. **Order**: (a) and (b) first, today; then (e), (c) and (d). (d) is the largest, and needs your review of the route list.
