# 09 — Security and RBAC

**Status: Decided** for the Python base blueprint (2026-11-17).  
Portable rules: [01 §8](./01-platform-architecture.md).  
Schema source adapted from [Features/Identity/authorization-schema.md](../Features/Identity/authorization-schema.md) (**Proposed** on .NET DACPAC; **Decided** here for Python-from-scratch).

---

## 1. Authentication (authn)

### Grants (tenant-bound)

Governing decision: [ADR 015](../Decisions/015-authorization-server-choice.md).

| Grant | Status | Use |
|---|---|---|
| **Authorization Code + PKCE** | **Default** | Every first-party client — web portals *and* native/mobile. PKCE is required, not optional, including for confidential clients |
| Refresh | Must | Rotation required — new refresh issued, previous rejected, reuse of a rotated token revokes the family |
| Client credentials | Must | Service accounts and machine-to-machine callers; never a person |
| Resource-owner password (ROPC) | **Deprecated — dev only** | Development and bootstrap. Off by default; enabled per tenant by an explicit setting; never offered to a portal. See removal trigger below |

**ROPC removal trigger:** the grant is deleted from the authorization server once every first-party client (main-web, admin-web, mobile, and the bootstrap tooling) has shipped on Authorization Code + PKCE. Until then, enabling it on a tenant writes an audit entry, and the setting is visible in the tenant configuration tree so it cannot be forgotten.

### Step-up (no bespoke grant)

There is **no custom MFA challenge grant**. Step-up is standard OIDC: the client re-runs the authorization-code flow with `acr_values` naming the required assurance level (for example `mfa`), and the server returns a token whose `acr`/`amr` claims record what was actually satisfied.

- A resource that needs step-up rejects a token whose `acr` is below its requirement with **401** and `WWW-Authenticate: Bearer error="insufficient_user_authentication", acr_values="mfa"` (RFC 9470), exactly as [ADR 015 §5](../Decisions/015-authorization-server-choice.md) specifies. The UI maps it to "re-authenticate", not to sign-out.
- The server, not the client, decides whether an existing session already satisfies the requested `acr`.
- This keeps MFA, passkeys, and any later assurance level on one mechanism instead of a parallel grant per factor.

### Rules

- Host sets `CurrentUser` from validated token/session.  
- Sessions store ids, security stamp, times — **not** raw tokens.  
- Never log or return passwords, refresh tokens, OTP codes, or access tokens in errors.  
- Signing keys from configured secret/cert store; rotation runbook required.  
- Lockout on failed attempts; revoke sessions on deactivate/password change.  
- MFA: TOTP Must; WebAuthn Must depth. An enrolled user cannot complete a flow with a password factor alone — the server refuses to issue a token below the required `acr`.  
- Account lifecycle tokens: stamp-bound HMAC or stored nonce **hash** only.

### BFF

The Bff host is **Must** for web portals ([10 §2](./10-base-capability-matrix.md), [13 §1](./13-ui-contracts-auth-and-data.md)) — it is not a mode a deployment opts into. Bff owns HTTP-only cookies, known proxies, sign-in rate limit, and multi-tab refresh coordination, at the same behavioral bar as the existing BffSession decisions. The SPA token adapter is a **dev and mobile** pattern only; production web never holds tokens in browser storage.

---

## 2. Authorization model (RBAC)

### Naming

| Business term | Table | Not the same as |
|---|---|---|
| User | `app_user` | — |
| Role | `role` | — |
| Feature (RBAC area) | `auth_feature` | `feature_definition` / `feature_value` (**flags**) |
| Functionality | `auth_functionality` | — |
| Role permission | `role_permission` | Functionality + **AccessLevel** |
| User permission | `user_permission` | Functionality + **AccessLevel** override |
| Feature flag | `feature_definition` + `feature_value` | Orthogonal gate |
| Quota | `tenant_entitlement` | Orthogonal |

Legacy names: MyOfficeAnswer `tenant_features` → `auth_feature`; `functionality` → `auth_functionality`.

### Feature → functionality

**Decided:** `auth_feature_id` on `auth_functionality` (**1:N**). No junction table in v1.

### Access levels

| Value | Code | Meaning |
|---|---|---|
| `0` | Deny | Explicit deny; wins over Read/Write |
| `1` | Read | Read-only |
| `2` | Write | Full access; implies Read |

Store as `SMALLINT` with `CHECK (access_level IN (0, 1, 2))`.

### Functionality kinds (UI metadata only — not security)

| Value | Code |
|---|---|
| `1` | Bucket |
| `2` | Tab |
| `3` | Action |
| `4` | Form |
| `5` | Api |

### Evaluation order

1. `auth_feature.is_enabled = false` **or** `auth_feature.is_active = false` → all children **fail closed**.  
2. `auth_functionality.is_active = false` → fail closed.  
3. Collect grants: all roles’ `role_permission` ∪ `user_permission`; any **Deny** wins.  
4. Required level: Write needs ≥ 2; Read needs ≥ 1.  
5. Optional later: feature **flag** / entitlement — never replace this path.

### Record checks

After the record is loaded, service invokes resource authorization (ownership/visibility). Controllers/routers do not encode record rules. Prefer NotFound when enumeration is a risk; otherwise Forbidden.

---

## 3. Tables (PostgreSQL shape)

### `auth_feature`

| Column | Rule |
|---|---|
| `id` | UUIDv7 PK |
| `code` | Immutable; module sync; admin does not invent |
| `name`, `description` | Display |
| `module` | Declaring module |
| `sort_order` | UI |
| `is_enabled` | Tenant packaging kill-switch |
| `is_active` | Retire by deactivate, not delete |
| audit + `concurrency_token` | Administered |

Unique `(code)`.

### `auth_functionality`

| Column | Rule |
|---|---|
| `id` | UUIDv7 PK |
| `auth_feature_id` | FK required |
| `code` | Executable key, e.g. `inventory.vendors` |
| `short_code` | Optional UI legacy bind; **not** used for security decisions |
| `kind` | 1–5 presentation |
| `module`, `sort_order`, `is_active` | |
| audit + concurrency | |

Unique `(code)`. Index `(auth_feature_id, sort_order)`.

### `role_permission`

`(id, role_id, auth_functionality_id, access_level)`  
Unique `(role_id, auth_functionality_id)`.

### `user_permission`

`(id, user_id, auth_functionality_id, access_level)`  
Unique `(user_id, auth_functionality_id)`.  
`access_level = 0` removes functionality even if a role granted Read/Write.  
No separate `is_denied` bit.

### Principals (unchanged ideas)

`app_user`, `role`, `user_role`, `external_login`, `user_session` — see [05](./05-data-model-and-schema.md).

---

## 4. Declaration and sync

Modules declare:

- `AuthFeatureDefinitionSource` → sync `auth_feature`  
- `AuthFunctionalityDefinitionSource` → sync `auth_functionality` (must reference a known feature code)

Definition sync is an **explicit fleet operation**, run by the same runner that applies migrations ([17](./17-tenant-fleet-data-access.md)) — on provision, on upgrade, or on demand. Starting an Api or worker host does **not** write auth rows into every tenant database; host start may sync the Platform DB only. Sync failure quarantines that tenant and fails the operation for it, rather than leaving a half-synced catalog behind. **Assignment cannot invent codes.**

Prefer **one functionality + access level** long-term (e.g. functionality `users` with Read/Write), not paired codes `users.read` / `users.write`. During port, mapping from legacy `.read`/`.write` codes is allowed as a migration aid.

---

## 5. API binding (Python)

Bind the requirement as a **route dependency**, not a stacked decorator. A decorator wrapping the endpoint function runs inside FastAPI's call stack after validation, and it is invisible to the OpenAPI schema; a dependency runs before the body and is introspectable.

```python
@router.get(
    "/vendors",
    dependencies=[Depends(require_permission("inventory.vendors", AccessLevel.READ))],
)
async def list_vendors(...):
    ...
```

### Emit the requirement into OpenAPI

`require_permission` registers the pair on the operation as an extension so the contract carries it:

```json
"x-required-permission": { "code": "inventory.vendors", "level": "READ" }
```

**Rule:** every permission-guarded operation emits `x-required-permission`. The client-side permission map in `ui/packages/permissions` is **generated** from that extension during OpenAPI codegen — it is not hand-maintained ([11 §5](./11-frontend-architecture.md)). A guarded operation missing the extension fails the contract gate, and a UI gate referencing a code the schema does not declare fails the same gate. This is how the server and the portals stay on one list of functionality codes.

`CurrentUser` snapshot: map of functionality code → effective access level (after kill-switch + deny merge).

### Snapshot freshness

| Concern | Rule |
|---|---|
| Maximum staleness | **30 seconds** across all Api replicas for both the permission snapshot and the security stamp |
| Invalidation channel | Redis pub/sub message on role, grant, deactivation, password, or stamp change, plus a per-user version key so a replica that missed the message still detects the change on its next read |
| Where cached | L1 in-process (≤30 s TTL) behind L2 Redis keyed `{tenant_key}:authz:{user_id}:{version}`. Never on disk and never in the browser |
| Cache unavailable | **Fail closed.** If the snapshot cannot be read or verified, the request is rejected; it does not fall through to a stale local copy or to "allow" |
| Revocation | Deactivation and explicit session revoke are immediate on the authenticating path, not merely within the 30-second window |

Matching client rules: [13 §3](./13-ui-contracts-auth-and-data.md).

---

## 6. External API access (API keys)

For partner and machine callers that are not an interactive person. Priority **Should** ([10 §1](./10-base-capability-matrix.md)). Tables: [05a §13](./05a-module-table-contracts.md).

| Rule | Detail |
|---|---|
| Hashed at rest | Only an Argon2id hash of the secret is stored. The secret is displayed once at creation and is unrecoverable afterwards |
| Prefix-identifiable | A short plaintext `prefix` is stored and shown in lists, logs, and audit so a key is traceable without the secret ever being logged |
| Scoped | A key grants `auth_functionality` code + access level pairs. Effective access is the **intersection** of the key scope and the owning principal's permissions — a key can never exceed its owner |
| Per-key rate limit | Optional stricter cap than the tenant cap; never looser ([01 §10](./01-platform-architecture.md)) |
| Expiry | Required by policy; a non-expiring key needs an explicit, audited override |
| Rotation | Create-new-then-revoke-old with an overlap window. There is no in-place secret edit |
| Last used | `last_used_at` written best-effort off the hot path so unused keys can be found and revoked |
| Revocation | Immediate and fail-closed; revoked keys are rejected before any handler runs |

Keys never carry an interactive session, never satisfy a step-up requirement, and are refused on credential and MFA endpoints.

---

## 7. Audit integrity

Pointer, not a duplicate: the full rules live in [19 — Data protection and compliance](./19-data-protection-and-compliance.md).

- `audit_entry` is append-only and tamper-evident (`prev_hash` / `entry_hash` chain); the application role has no UPDATE or DELETE grant.
- Retention is partition `DETACH`, not a mass delete ([05 §2](./05-data-model-and-schema.md)).
- Details carry field names and safe codes — never values, tokens, OTP codes, or identifiers.
- Impersonated actions write **both** subjects (`actor_user_id` and `impersonator_user_id`).

## 8. Data protection and key hierarchy

Pointer: [19](./19-data-protection-and-compliance.md).

- Envelope encryption with a KMS root key; per-tenant data keys; field-level protection for `protected_secret`, `secrets_protected`, `stored_value` (secret settings), and `signing_secret_protected`.
- Key rotation is a runbook with overlapping key ids, not a redeploy.
- Classification decides what may be logged, cached, or sent to an AI worker; regulated domain data lives in the tenant database under those rules ([01 §1](./01-platform-architecture.md)).

## 9. Outbound HTTP safety and webhook governance

Pointer: [19](./19-data-protection-and-compliance.md); matching platform rule in [01 §10](./01-platform-architecture.md).

- Tenant-supplied URLs (webhook targets, integration endpoints) resolve DNS first and are refused when they land on loopback, link-local, cloud metadata, or private ranges — re-checked at connect time, not only at save time.
- Outbound calls use an allow-listed scheme and port, a bounded redirect count with the guard re-applied per hop, and a hard timeout.
- Webhook payloads are signed with a rotating secret that keeps a previous value during overlap, carry a replay-guard delivery key, and ship ids and codes only.

## 10. Authorization server model

The choice of authorization server — build on a library versus run a dedicated product — is governed by [ADR 015](../Decisions/015-authorization-server-choice.md), not by this page. What this page fixes regardless of that choice: tenant-bound tokens, Authorization Code + PKCE as the default, refresh rotation with reuse detection, `acr_values` step-up, and signing material from a configured secret store with overlapping `kid`s during rotation.

---

## 11. Example (Inventory)

| auth_feature.code | auth_functionality.code | kind |
|---|---|---|
| `invdb` | `inventory.vendors` | Bucket |
| `invdb` | `inventory.products` | Bucket |
| `invdb` | `inventory.add_serial_number` | Action |

Role “Inventory Clerk”: vendors Read, products Write, add_serial_number Deny.  
If `invdb.is_enabled = false`, all evaluate denied.

---

## 12. Out of RBAC matrix

| Concern | Home |
|---|---|
| Feature flags | `feature_definition` / `feature_value` |
| Quotas | `tenant_entitlement` |
| Settings | `setting_*` |
| OAuth protocol tables | Auth adapter private schema |

---

## 13. Explicitly Open (not in v1 schema)

- Facility/org **scope** on grants (ABAC-lite)  
- True M:N feature↔functionality  
- Access levels beyond Deny/Read/Write (`Approve`, `Export`)  
- DDL binding of `auth_feature` to Stage-5 flags  

---

## 14. Test obligations

- Refresh rotation rejects previous token; reuse revokes the family  
- Tenant B cannot refresh tenant A token  
- Deny overrides role Write  
- Disabled `auth_feature` fails closed  
- Inactive user / stamp mismatch rejected  
- Permission change is visible on every replica within 30 s; unreachable cache rejects the request  
- A guarded operation without `x-required-permission` fails the contract gate  
- API key cannot exceed its owner's permissions; revoked key is refused  
- Cross-tenant repository isolation  

---

## Neighbor

- Data DDL: [05](./05-data-model-and-schema.md)  
- Table contracts: [05a](./05a-module-table-contracts.md)  
- Matrix: [10](./10-base-capability-matrix.md)  
- Data protection: [19](./19-data-protection-and-compliance.md)
