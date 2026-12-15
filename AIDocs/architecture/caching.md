# Caching design (D44)

Status: **approved 2026-12-14**; slice 1 (the cache service and the `/auth/me` session) built. Lane: red (identity, authorization, tenancy).

## Why

The Valkey client exists (`backend/src/connect/integrations/cache/redis.py`, ADR-013) but nothing uses it. Every `/auth/me` call reads the registry, the user and the role from the database. Every protected route reads grants from the tenant database (`platform/auth/permissions.py`). Module settings and integration connections are read from the database on every use.

The blueprint already sets the rules:

- 01 §8 "Current user snapshot": permission snapshot cached, invalidated on role, permission, deactivation and credential changes, **at most 30 seconds stale** across API replicas, **fail closed** for authorization.
- 01 base capability "Cache": tenant key in every key; no tokens, OTP codes or PHI; **version bump invalidation** for config families.

## What the old system did (MyOfficeAnswer, .NET)

Kept, because it worked:

| Old | New |
|---|---|
| `CacheKey` constants per feature with the tenant code first (`MOA.User.{tenant}.Session.{user}`, `MOA.Settings.{tenant}.{key}`, `MOA.Integration.{tenant}.{name}`) | One key-builder module per family; the tenant is added by `TenantCache`, never by the caller |
| `GetAsync(key, acquire)` cache-aside: miss runs the loader, stores the result | `read_through` (and the existing `read_through_fail_closed` for authorization) |
| Session cleared on sign-in, on role change and on account change | Same events, plus permission, deactivation and tenant lifecycle changes |
| Tenant settings and integration config cached per tenant and cleared together | Same, by a per-tenant version number instead of a prefix scan |
| Per-request memory cache in front of Redis | Kept for grants: one lookup per request even when several dependencies ask |

Changed, because it was weak:

| Old weakness | Fix |
|---|---|
| Settings were read **only** from the cache (`TryGetItem`); a miss returned null, so a cold or flushed cache broke features until a reload job ran | Every read falls back to the database; the cache is never the source of truth |
| `int.MaxValue` lifetimes | Every entry expires (the client refuses a key without a TTL); short TTLs per family below |
| `RemoveByPrefix` used `KEYS` and an in-process static key list, which is slow on a big cache and wrong with more than one server | Version key per tenant and family: bump it and old entries are never read again; they expire on their own |
| Role change cleared only two system users' sessions; other people kept old roles for 8 hours | Role or permission change bumps the tenant's grants version, so every person's snapshot is refreshed |
| 8 h absolute plus sliding expiry on the session | 5 minutes for the session, 30 s for grants (the blueprint's limit) |
| Integration credentials (user, password) stored in the cache in clear text | Only `secret_ref` and non-secret settings are cached; secrets stay in the secret store |
| `.Result` blocking calls | async throughout |

## Families, keys and lifetimes

Keys are written by `TenantCache` under the namespace `ca` (the old system used `MOA`), so stored keys look like `ca:t:{tenant_key}:v{schema}:{family}:{generation}:{key}`. One top-level prefix, then the tenant, then the family: the instance can be shared, ACLs and monitoring match `ca:*`, and tenant isolation is enforced in one place. The tenant key is `t` + the tenant UUID in hex (matches the client's `^[a-z][a-z0-9]{2,39}$`). Values are JSON. `v1` in each key is the schema version: change the shape, change the number.

| Family | Key | TTL | Read rule | Invalidated by |
|---|---|---|---|---|
| Grants snapshot | `v1:grants:{gen}:{user_id}` | 30 s | fail closed (`read_through_fail_closed`) | bump `gen:grants` on any write to `user_role`, `role_permission`, `user_permission`, `auth_functionality`; delete on user deactivation |
| Session (`/me`) | `v1:session:{gen}:{user_id}` | 300 s | read through; a refusal is never stored | forget on role change, removal, rename, activation change |
| Module settings | `v1:settings:{gen}:{module}` | 600 s | read through; cache down = database | bump `gen:settings` on any settings save |
| Integration connections | `v1:integrations:{gen}:{connection_id}` and `:all` | 600 s | read through; cache down = database | bump `gen:integrations` on create, update, disable |

`{gen}` is read from `gen:{family}`: `0` until the first bump, then a random value with a 7-day TTL. A bump writes a new random value, so a generation can never repeat, even after its key expires. If the bump fails because the cache is down, the TTL bounds the staleness. Grants are bounded to 30 s either way, as the blueprint requires.

The session entry holds only the person: id, email, full name and role. The organization's name, code and lifecycle are read from the registry (which has its own short in-process cache) on every call, so an approval or rename shows at once. Email and name are personal data, not PHI; the blueprint bars tokens, one-time codes and PHI from the cache, and this family stores none of them. Authorization never depends on this entry: the token resolver reads the person's status and role from the tenant database on every request.

**Import direction (decision for review).** `platform/cache.py` is the one platform file that imports `connect.integrations.cache.redis`, so that modules import `connect.platform.cache` and never the Redis client. The blueprint names "cache client" among the platform ports (01 intro); this is that port. `lint-imports` passes.

## Code shape

- `platform/cache.py`: `CacheFamily` (name, TTL at most a day, schema number), `get_cache(settings)` (the process `CacheService`; with `CONNECT_CACHE_URL` unset it reads through to the database), `for_tenant(tenant_id)` giving `get_or_load`, `forget`, `bump`. Modules import this, not `redis`.
- Invalidation after commit: code that changes cached data calls `note_change(session, family, key)` on its tenant session; `Databases.tenant` applies the notes once the session commits (the same pattern as the sign-in directory notes), and drops them on rollback.
- API host lifespan opens and closes the client next to the databases.
- `permissions.require_permission` reads the grants snapshot (one `_ALL_GRANTS` query on a miss, the same query `granted_codes` uses) instead of one query per route, and keeps it on `request.state` for the rest of the request.
- `/auth/me` reads the session snapshot.
- Role, permission and user repositories call the invalidation after their transaction commits.

## Slices

1. **Cache service and session** (built): the service, wiring, `/auth/me`, and invalidation on role change, removal from the organization, rename and activation change. Tests: tenant isolation, read-through, forget and bump, cache down, refusals never stored, unreadable entries reloaded, cleared after commit and not after rollback.
2. **Grants snapshot** in `require_permission`, fail closed, 30 s.
3. **Integration connections and module settings**: the two config families above.
4. Later, as each is built: feature flags (fail closed), dashboard counts, reference data, token caches for vendor APIs (encrypted, never in logs).

## Not doing now

Pub/sub push invalidation, stampede locks, a per-request memory layer, a cache admin screen, clearing the session on sign-in (the BFF signs in, in another process) and on organization rename or lifecycle change (control-plane writes; the five-minute TTL bounds them). The version key and short TTLs meet the blueprint's 30 s limit without them.
