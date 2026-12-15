# Authorization base: roles, permissions and the access snapshot (D49)

Status: **approved**, 2026-12-15. Lane: red (identity, tenancy, schema, Hydra).

## What we are building

Connect Answer is permission-driven, like the old product: a person's role, plus their own overrides, decides which screens they see and which operations they may do on them. The old product cached each signed-in person's session at login with their read and write functionality lists (`CurrentUser.UserModel.RoleAccess` / `FullControl`, 8 h absolute, 15 min sliding). Every `[Permission(FunctionalityCode, ActionType)]` check read that cached session.

This change gives Connect Answer the same model, built on what already exists and polished to blueprint 09:

1. **One rule, decided on the server.** Feature → functionality → role grants plus the person's own grants, at deny, read or write. A deny wins.
2. **A snapshot of that rule for each person.** It is built at sign-in and cached together with the person's session. Every permission check reads it, and changes clear it at once.
3. **The snapshot for the UI:** `GET /auth/me/access`.
4. **Third-party applications as first-class callers.** An organization registers a partner's application, which gets a client id and a secret (or a key pair) from Hydra and asks Hydra for access tokens. The application then holds a role and permissions in the same catalog as people, so the same `needs()` checks govern it.
5. **Wired end to end on two screens first:** the patient index (patient search, `GET /tenants/{id}/contacts`) and the order index (order buckets, `GET /tenants/{id}/orders`). Every other screen comes later, one module at a time, the same way.

The server-side rule is central: `needs()` already guards about 1,750 routes, so every one of them uses the improved rule and the snapshot from day one. "Only patient and order index" applies to the UI wiring and the end-to-end tests, not to the server check.

## What already exists and stays

- **The catalog in code:** `platform/security/catalog.py`, with 33 features and 154 functionalities, copied into every tenant database by the fleet runner (D35). Assignment cannot invent codes. Retired codes are marked inactive, never deleted.
- **Levels and grants:** 0 deny, 1 read, 2 write, in `role_permission` and `user_permission` (with `granted_by`). Organizations have custom roles (t_0072). One person's permissions are edited on the Users page (D36).
- **The route check:** `**needs(code, level)` gives the check and `x-required-permission` together, and a test keeps it on every client route. Both list APIs already declare it: contacts `contacts.see`, orders `orders.see`.
- **Deactivation:** it is checked on every request.
- **Codes as screen and operation pairs:** `orders.see`, `orders.change`, `orders.approve`, `orders.medical.see`. This is the same detail the old product's functionality codes gave. Blueprint 09 §4 allows it.
- **One role per person, plus their own overrides.**
- **Codes as table keys,** not the blueprint's UUID ids. Codes are immutable and the grants reference them.

## What changes

### 1. The rule, as blueprint 09 §2 states it

1. **Feature off or retired: closed.** This needs a new `auth_feature.is_enabled` column, the blueprint's per-tenant kill switch; it defaults to on, so nothing changes today.
2. **Functionality retired: closed,** for role grants and the person's own grants alike. Today a person's own grant on a retired code still counts.
3. **Deny wins;** otherwise the highest grant counts; with no grant at all, the answer is deny.
4. **Levels:** write needs 2; read needs 1.

All four are decided in one query that builds the snapshot. `granted_level`, `granted_levels` and `granted_codes` use the same rule, so the AI tools and the reports agree with the routes.

Not in this change: tying staff-managed organization modules (`tenant_modules`) to features. The two lists don't line up yet, and that needs a product decision first. Until then `is_enabled` stays on, and `require_module` stays as it is.

### 2. Staff refused centrally on client routes

**Today:** `require_permission` lets any staff token through, and about 40 per-module `kind != "client"` checks then refuse staff.

**Proposed:** `require_permission` refuses staff. A client route that really serves staff opts in with `needs(code, level, staff=True)`, and a test lists every one of them. The per-module checks stay, as a second line.

### 3. The cached session with the snapshot inside (blueprint 09 §5, 01 §8)

**What's in the entry** (one per person, family `session` in the D44 cache, key `ca:t{tenant}:v1:session:{gen}:{user_id}`):

- `user_id`, email, full name, active, and role;
- the snapshot: `code → level`, at read or write only;
- when it was built.

There are no tokens, codes, passwords or PHI in it. Email and name are personal data, held under the D44 rules.

**When it is built:**

- **At sign-in.** The BFF calls `/auth/me` right after the platform sign-in, and that call builds the entry.
- **On a miss.** Any request with no entry rebuilds it from the database: one query for the person and role, and one for the grants.

**How long it lives** (like the old product, with an absolute cap):

- **Sliding:** 30 minutes idle. Each read pushes the expiry back 30 minutes.
- **Absolute:** 8 hours from the build, after which it is rebuilt even if it was used all along.
- **Expiry is not sign-out.** When the entry expires, the person stays signed in and the next request rebuilds it. The BFF and Hydra session decides how long someone stays signed in.

**Changes reach it at once:**

- **Cleared after the commit of** any write to `app_user` (deactivate, rename), `user_role`, `role`, `role_permission`, `user_permission` or `auth_feature.is_enabled`:
  - a change to one person: their entry is forgotten;
  - a change to a role or a feature: the organization's generation is bumped, so everyone's entry is rebuilt on their next request.
- **It can't be missed.** The same clear also goes into the tenant outbox in that transaction, and the outbox worker repeats it. So if Valkey is down during the change and comes back holding old entries, they are still cleared.
- **Catalog sync:** the fleet runner bumps the generation of each organization it syncs.
- This is what meets the blueprint's 30-second limit; the long lifetime does not weaken it.

**Every request:**

- The token resolver reads the entry instead of its two database reads today (the person, active, and role).
- `needs()` reads the snapshot from the same entry, so on a hit, a protected request makes no database read for sign-in or permissions (about three today).
- The entry is kept on `request.state` for the rest of the request.

**Fail closed:** with Valkey down, the entry is built from the database, which is fresh. With that failing too, the request is refused with 503. Nothing is ever granted from a guess or a stale copy.

### 4. `GET /auth/me/access` for the UI

Design: `AIDocs/14-Demo-Delivery/designs/me-access.md`.

- **Response:** the role and the snapshot, `{ "orders.see": "write", "contacts.see": "read", … }`. The level words are the ones the existing person-access API (D36) and `useClassicAccess` already use.
- **Cost:** it is read from the cached entry, so the UI can re-ask on session events and every 30 s with no database read on a hit.

### 5. Catalog details for screens and the role editor (blueprint 09 §3)

Display fields only, never used for security:

- `auth_feature`: `description` and `sort_order`.
- `auth_functionality`: `kind` (1 screen, 2 tab, 3 action, 4 form, 5 API), `description` and `sort_order`.

They are declared in the code catalog and synced. In this change, the contacts and orders functionalities get real kinds and descriptions; the rest default to "screen" until their module is wired.

### 6. The two screens

- **Today:** `useClassicAccess` (`classic/shell/access.ts`) gets the person's permissions from the people-administration API. Most members may not read that, so the hook falls back to showing everything.
- **Change:** it reads `/auth/me/access` instead, so every person gets their real permissions.
- **Patient index** (`PatientSearchPage`):
  - search needs `contacts.see`;
  - "Add patient" needs `contacts.change` at write;
  - the patient's medical columns or links need `contacts.patient_profile.see`.
- **Order index** (order buckets, `orderGrid`):
  - the grid needs `orders.see`;
  - change actions need `orders.change`;
  - approve needs `orders.approve`;
  - delete needs `orders.delete`.
- **Without the "see" permission,** the screen says plainly what is missing, using the existing words in `lib/access.ts`, and its menu entry is hidden. The API still enforces every call.

### 7. Third-party applications (integration clients)

**Today:** `identity_api_accounts` (t_0082) is our own client-credentials server: we issue our own `cat_` tokens at `POST /partner/token`, with two private scopes (`products.read`, `products.write`), outside Hydra and outside the permission catalog, on separate `/partner/*` routes.

**Proposed:** Hydra issues every token, for people and for applications alike. An application is a principal with a role, like a person.

- **Registration.** An owner or administrator registers an application (permission `organization.api_accounts`). Our identity module creates the Hydra OAuth2 client through Hydra's admin API, which is reachable on the private network only. Every client has:
  - grant `client_credentials` only, with no refresh token;
  - JWT access tokens, our API as the only audience, and a short lifetime (15 minutes);
  - client authentication by **`private_key_jwt`** (RFC 7523; the partner keeps the private key and we hold only its public JWKS). This is the preferred method, and the one SMART Backend Services requires for healthcare partners. `client_secret_basic` is allowed for partners that can't sign: the secret is shown once and Hydra keeps only its hash.
- **Our record:** `identity_api_clients` in the tenant database. It holds the name, the Hydra client id, **the role**, the **owner** (the person responsible), status, an expiry (required by policy), created by, last used, and revoked at. It replaces `identity_api_accounts` and `identity_api_tokens`.
- **Permissions, the same rule as people:**
  - **Grants:** the application holds an organization role. Typically a custom "Integration" role with exactly the codes it needs, which is the same role editor and the same grants as people.
  - **Its own overrides:** `identity_api_client_permission`, the same shape as `user_permission`. A deny wins.
  - **Capped by its owner** (blueprint 09 §6): its effective level for any code is never higher than its owner's. If the owner loses a permission or is deactivated, the application loses it too.
- **Tokens:**
  - Hydra calls our **token hook** for each client-credentials grant.
  - The hook looks up the client, refuses it if revoked, expired or unknown, and adds `tid` (the organization) and `act: "app"` to the token.
  - The API verifies the token as today, and the resolver builds an application principal (`kind = "app"`).
  - Its cached entry and snapshot work exactly like a person's (§3), keyed by the client.
- **Revocation is immediate.** Revoking deletes the Hydra client, so no new tokens are issued, and clears the application's cache entry, so a token already issued is refused on its next call even though it hasn't expired.
- **Rotation:**
  - Key pairs rotate by publishing a new key in the JWKS next to the old one.
  - A secret rotates by adding a second Hydra client to the same application for an overlap window (none, one hour or one day, as today), then deleting the old one.
- **Which routes an application may call: deny by default.**
  - An application reaches a client route only if the route opts in with `needs(code, level, apps=True)`, and the route's permission check then decides.
  - A route opts in once its module confirms that a write by an application records the actor correctly (actor kind `app`, with the client id in the audit log and change trail, not a person's id).
  - In this change, the patient and order list APIs and the product feed opt in. The `/partner/products` routes move onto them.
- **Audit:** registering, rotating, revoking, and each token issued or refused are written to the organization's audit log, never with the secret or the token. `last_used_at` is written off the request path.

### 8. Hydra changes

- **Token hook** (`oauth2.token_hook`) to an internal API endpoint, authenticated with a shared key from Key Vault. For client-credentials grants it adds `tid` and `act`. People's tokens keep getting `tid` from the consent session, as today.
- **`tid` at the top level of the token** (`oauth2.allowed_top_level_claims`); the verifier already accepts `ext.tid`.
- **The admin API (4445) on the private network only.** Only the identity module's Hydra adapter calls it, through `integrations.ports`.
- **Per-client settings**, as §7 lists: the grant type, the JWT strategy, the audience, the lifetime and the authentication method.
- **No change** to people's sign-in, the PKCE flow, MFA or the BFF.

### 9. Standards this follows

| Standard | Where it shows |
|---|---|
| OAuth 2.0 Security BCP, RFC 9700 | Authorization code with PKCE for people (BFF), no implicit or password grant, short-lived audience-bound tokens, refresh rotation |
| OAuth 2.1 (IETF draft, not yet an RFC) | The same shape; nothing here conflicts with it |
| JWT access tokens, RFC 9068 | Hydra issues JWT access tokens for people and applications |
| Client authentication with signed JWTs, RFC 7523 (`private_key_jwt`) | The preferred method for applications |
| HL7 SMART Backend Services | Healthcare partners: client credentials with asymmetric keys |
| Step-up, RFC 9470 | Already used for MFA (blueprint 09 §1) |
| OWASP ASVS 5.0, V8 Authorization | Deny by default; decided on the server; checks at both function level (`needs()`) and record level (the use cases' record checks and the branch scope, G3) |
| OWASP API Security Top 10 (2023) | API1 object-level and API5 function-level authorization are covered by the two levels above; applications are refused on routes that haven't opted in |
| NIST RBAC (INCITS 359) with per-subject overrides | Roles, grants, and a deny that wins |
| HIPAA Security Rule §164.312 | Unique identity for every caller, people and applications alike; access control; audit of access changes |

**Later (not in this change):**

- Sender-constrained tokens (DPoP, RFC 9449, or mTLS, RFC 8705) for applications that handle PHI, once Hydra's support is confirmed.
- Resource indicators (RFC 8707), if we split into several APIs.

### 10. Single sign-on (later, kept in mind)

- **How it would work:** SSO changes only how a person proves who they are. Hydra's login step would accept an external identity provider (OIDC or SAML through a broker), the blueprint's `external_login` table would link that identity to an `app_user`, and from there the role, the grants and the snapshot are exactly as above.
- **What it needs from this design:** nothing in it may assume a password sign-in, so the session entry is built from the `app_user`, not from the sign-in method.
- **Today:** the sample SSO for one client stays as it is.

## Data model

- **Tenant migration (forward-only):**
  - `auth_feature`: `is_enabled boolean NOT NULL DEFAULT true`, `description text NOT NULL DEFAULT ''`, `sort_order smallint NOT NULL DEFAULT 0`.
  - `auth_functionality`: `kind smallint NOT NULL DEFAULT 1 CHECK (kind BETWEEN 1 AND 5)`, `description text NOT NULL DEFAULT ''`, `sort_order smallint NOT NULL DEFAULT 0`.
- **Tenant migration, applications:**
  - `identity_api_clients`: id, name, `hydra_client_id` (unique), `role` (FK `role`), `owner_user_id` (FK `app_user`), `auth_method`, status, `expires_at`, `created_by`, `created_at`, `last_used_at`, `revoked_at`;
  - `identity_api_client_permission`: client, functionality code and level, the same shape and rules as `user_permission`;
  - `identity_api_accounts` and `identity_api_tokens` are retired (see question 2).
- No control-plane change and no row-level security change.

## Acceptance criteria (the test-author writes these first, as protected invariants)

1. A deny on the person beats write on the role, for the route and in the snapshot.
2. A feature with `is_enabled` false: its routes answer 403 and its codes are absent from the snapshot.
3. A retired functionality is closed even with the person's own write grant.
4. A staff token on a client route without `staff=True` gets 403.
5. Changing a person's role or own grants, a role's grants, or deactivating someone is visible on that person's next request, also when Valkey was down during the change.
6. An entry unused for 30 minutes is gone; an entry used continuously is rebuilt after 8 hours; neither signs the person out.
7. On a hit, a protected request makes no database read for sign-in or permissions. With Valkey down it answers from the database; with the database also down, it returns 503 and never allows.
8. `/auth/me/access` returns exactly the levels `require_permission` would decide, for every code.
9. An application gets a token from Hydra with client credentials (`private_key_jwt`, and a secret); the token carries `tid` and `act: "app"`.
10. An application can do what its role and own grants allow, never more than its owner; a route that hasn't opted in refuses it.
11. A revoked application's existing token is refused on its next call; an expired or unknown client gets no token.
12. Patient index: a member without `contacts.change` sees no "Add patient", and one without `contacts.see` sees the no-access state. Order index: the same for `orders.see`, `orders.change`, `orders.approve` and `orders.delete`. These are checked in the browser by the qa agent.

## Slices (each one PR a person can review in about 15 minutes)

1. **The rule and the data:** the migration, the catalog details, the one-query snapshot behind `needs()` and the `granted_*` helpers, the retired-code fix, and staff refused centrally. The server is complete for every route.
2. **`/auth/me/access` and the two screens:** `useClassicAccess` reads it, and the patient index and order index are wired to it. This unblocks Mahesh's M3 menu.
3. **The cached session with the snapshot:** sliding 30 minutes and absolute 8 hours, read by the token resolver and `needs()`, cleared after commit and through the outbox. This needs PR 20928 (D44) merged first.
4. **Applications, part 1:** the Hydra token hook and settings, the application tables, registration, rotation and revocation through Hydra's admin API, and the application principal with its snapshot.
5. **Applications, part 2:** the `apps=True` opt-in, actor kind `app` in the audit log and change trail, the patient and order list APIs and the product feed opened to applications, `/partner/*` moved onto them, and the old accounts retired.

Slices 1 and 2 come first, for Mahesh. Slice 3 needs PR 20928. Slices 4 and 5 can run beside 2 and 3 once slice 1 is in.

## Later, one module at a time

- Open more routes to applications, module by module, as each confirms its actor handling.
- Single sign-on (§10), and sender-constrained tokens (§9).

- Wire each module's screens to the snapshot the same way.
- Tie the organization's modules (`tenant_modules`) to `auth_feature.is_enabled`, once product decides which features each module covers.
- Fill in kinds and descriptions for the other modules' functionalities as their screens are wired.

## Questions for approval

1. Applications hold a role plus their own overrides, **capped by their owner's permissions** (blueprint 09 §6).
2. Replace `identity_api_accounts`, our own `cat_` tokens, outright, with no period of running both. This is safe only if no production organization uses them yet: secrets are kept as hashes, so they can't be moved into Hydra.
3. Application tokens last 15 minutes. `private_key_jwt` is preferred and a secret is allowed.
4. Staff and applications reach client routes only where a route opts in (`staff=True`, `apps=True`).

## To check during the build

- The token hook firing for client-credentials grants on Hydra v26.2: the Ory docs cover the hook and `private_key_jwt` separately, and the combination is still to be proven in a test.
- Hydra's support for sender-constrained tokens (DPoP), for later.
