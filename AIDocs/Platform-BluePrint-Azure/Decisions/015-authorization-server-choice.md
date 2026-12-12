# 015 — Authorization server choice

**Status: Decided** (2026-11-17).

Supersedes the implicit "Authlib implements our grants" assumption in the early Python blueprint drafts. Binds [09-security-and-rbac.md](../PythonPlatform/09-security-and-rbac.md), [02 §2.3](../PythonPlatform/02-tech-stack-python-postgres-react.md), and the key-rotation timeline in [19 §7](../PythonPlatform/19-data-protection-and-compliance.md).

## Context

The Python base platform needs OAuth 2.1 / OIDC for React web portals (through the BFF), an Expo mobile app, service accounts, and future external IdP federation — across a **database-per-tenant** fleet ([014](./014-python-postgres-backend-of-record.md), [01 §5](../PythonPlatform/01-platform-architecture.md)).

Four facts constrain the choice:

1. **Users live in the tenant database.** `app_user`, `role`, `role_permission`, `user_permission`, MFA enrolments, and the security stamp are tenant-owned ([05 §5](../PythonPlatform/05-data-model-and-schema.md), [09](../PythonPlatform/09-security-and-rbac.md)). Any option that wants to own the user store duplicates the system of record.
2. **The token endpoint must not depend on a tenant database.** It authenticates clients and issues tokens under load and during partial outages; coupling it to one of 1 000 tenant databases makes every tenant database a login dependency.
3. **The protocol surface is large and unforgiving.** Authorization Code + PKCE, refresh rotation with reuse detection, revocation, introspection, discovery, JWKS rotation, consent, back-channel logout, and later device code and token exchange. Each has known attack classes — code injection, mix-up, redirect-URI matching, PKCE downgrade, refresh replay.
4. **Nothing is built yet.** This is the cheapest moment to choose.

The three realistic options:

| Option | Shape | Owns users? |
|---|---|---|
| **A — Authlib in-process** | We implement the authorization server inside `api` using Authlib's OAuth primitives | No (we do) |
| **B — Full IdP with tenant-per-realm/org** (Keycloak, Zitadel) | A product that owns identity; tenants map to realms or organizations | **Yes** |
| **C — Headless certified authorization server** (Ory Hydra) | Implements only the OAuth/OIDC protocol; delegates login and consent back to our application over a defined flow | No |

Option A means owning a security-critical protocol implementation forever — every CVE, every spec clarification, every certification question. Option B means the IdP becomes the identity system of record, which contradicts fact 1, and the realm-per-tenant pattern has well-documented operational limits in the high hundreds of realms (startup time, cache footprint, admin API cost) — exactly the scale this platform targets ([016](./016-tenant-placement-and-fleet-scale.md)). Reading the tenant database from a Java federation SPI to avoid duplicating users trades a Python problem for a heavier Java one.

Option C fits fact 1 exactly: the authorization server handles the protocol, and the login/consent application — ours, in Python, branded per tenant, authenticating against the tenant database, running our MFA and lockout rules — handles identity. We were going to build that login application regardless.

## Decision

**Adopt a headless, OpenID-certified authorization server. Ory Hydra is the named default.** Login and consent are delegated to a platform-owned login application that authenticates users against the tenant database. Authlib is retained as a **library** for JOSE operations, resource-server token validation, and the local-development stub — not as the authorization server.

The following are pinned regardless of which certified headless server is deployed.

### 1. Issuer and audience — shared issuer per region, tenant as a claim

| Item | Decision |
|---|---|
| Issuer | **One per region**: `https://auth.{region}.{domain}/`. Not per tenant |
| Tenant binding | A `tid` claim (tenant key) in every access and ID token, set by the login application from the authenticated session |
| Audience | `aud` is the resource identifier (`https://api.{region}.{domain}`); the client id appears in `azp` |
| Enforcement | The API rejects a token whose `tid` ≠ the resolved tenant with **403** `tenant_token_mismatch`, **before** any permission check. This is the isolation boundary; the shared issuer is not |
| Why not per-tenant issuers | N issuers means N discovery documents, N JWKS endpoints, N key rotations, and an issuer-aware validator cache on every resource server. At 1 000+ tenants that is an operational system in its own right, and it buys isolation that the `tid` check plus database-per-tenant already provide |
| Why per **region** | Residency ([18 §5](../PythonPlatform/18-tenant-placement-residency-and-cost.md)). An EU tenant's tokens, keys, and login events stay in the EU |

### 2. Signing keys — shared per issuer

| Item | Decision |
|---|---|
| Algorithm | **ES256** (EC P-256); RS256 offered for clients that cannot do EC |
| Scope | One active signing key per issuer (therefore per region), **not** per tenant |
| Generation | In KMS/HSM; private material never leaves it |
| `kid` | Mandatory in every token header; unknown `kid` → reject |
| Rotation | 90 days, with the publish → propagate (30 min) → activate → **24 h dual-validation** → retire → destroy timeline in [19 §7](../PythonPlatform/19-data-protection-and-compliance.md) |
| Validator cache | JWKS cached 300 s; an unknown `kid` forces one refresh, rate-limited to 1/min per issuer |
| Emergency | Immediate publish + activate + retire, plus revocation of all refresh tokens for the issuer |
| Accepted risk | A compromised signing key allows forging tokens for every tenant in that region. Mitigations: non-exportable KMS keys, short access-token lifetime, the `tid` check, the security-stamp check on every authenticated request, and per-region blast-radius containment |
| **Open** | Per-tenant signing keys for `dedicated`-tier tenants, served from a per-tenant JWKS path. Recommended default: **not** in v1; revisit when a `dedicated` contract requires cryptographic token isolation |

### 3. OAuth client registrations live in the control plane

| Decision | Rationale |
|---|---|
| Client registrations live in the **authorization server's own database**, which is a control-plane-tier store — **not** in tenant databases | The token endpoint must authenticate a client without opening a tenant database (fact 2). Putting clients in tenant databases makes every login depend on tenant-database availability and on knowing the tenant *before* the client is authenticated |
| Platform clients (`main-web`, `admin-web`, `mobile`, `bff`) are registered **once** per region and are tenant-independent | They are the same application for every tenant; the tenant is established by the login flow, not by the client |
| Tenant-scoped clients (service accounts, API keys for integrations) carry `tenant_key` in client metadata, and the issued token carries that `tid` | A service-account token is bound to one tenant and cannot be replayed against another |
| The tenant database holds a **read-only projection** (`tenant_oauth_client`: client id, name, owner, created_at, last_used_at, status) for the admin UI | Tenant admins can see and revoke their service accounts without the tenant database becoming the registration authority |
| Dynamic client registration (RFC 7591) is **disabled** | Registration is an operator or tenant-admin action through the platform API, which applies entitlement checks and redirect-URI policy |
| Redirect URIs | Exact string match, HTTPS only (custom scheme or `https` app link for mobile), no wildcards, no open paths |

### 4. Grants, token lifetimes, revocation, introspection

| Grant | Status |
|---|---|
| **Authorization Code + PKCE (S256)** | **The** production grant for people — web (via BFF), mobile (system browser, never an embedded webview), admin |
| Refresh | Enabled, **rotating**, with reuse detection |
| Client credentials | Service accounts; `tenant_key` from client metadata |
| **DPoP (RFC 9449)** sender-constrained tokens | **v1 for the mobile client**: refresh and access tokens are bound to a device key held in the platform keystore, so a stolen token is useless off-device. The BFF is already sender-constrained by its cookie session. Configuration targets the **FAPI 2.0 Security Profile** as the bar for the authorization server |
| Token exchange (RFC 8693) | Later, for delegated service-to-service calls. Not v1 |
| Device code | Later, if a kiosk or TV surface appears |
| **Resource owner password (ROPC)** | **Deprecated. Development and automated-test only**, behind an explicit non-production setting, never offered to portals, removed before GA |
| Implicit, hybrid | Never |

| Token | Format | Lifetime |
|---|---|---|
| Access (user) | JWT, ES256 | **15 min** |
| Access (service account) | **Opaque** (introspected) | 60 min |
| Refresh (web/BFF) | Opaque, rotating | 8 h idle / 24 h absolute |
| Refresh (mobile) | Opaque, rotating | 30 d idle / 90 d absolute |
| ID token | JWT | 60 min |
| Authorization code | — | 60 s, single use |
| Back-channel logout token | JWT | 5 min |

| Mechanism | Decision |
|---|---|
| Revocation | **RFC 7009** on refresh and opaque access tokens. Revoking a refresh token revokes its whole rotation **family** |
| Refresh reuse detection | Presenting a already-rotated refresh token revokes the family and raises a security event ([20 §4](../PythonPlatform/20-reliability-dr-and-slos.md) alert 29) |
| Introspection | **RFC 7662**, for opaque service-account tokens and for the BFF when it needs authoritative state. Not on the hot path for JWT access tokens |
| JWT access-token revocation reality | A 15-minute JWT cannot be un-issued. The practical revocation path is the **security stamp**: deactivation, password change, role change, and permission change bump the stamp, and the resource server rejects a token whose stamp is stale, with ≤ **30 s** staleness across replicas ([01 §8](../PythonPlatform/01-platform-architecture.md), [09 §1](../PythonPlatform/09-security-and-rbac.md)). Tenant suspension revokes sessions and refresh tokens outright ([16 §4](../PythonPlatform/16-tenant-lifecycle-and-control-plane.md)) |
| **Back-channel logout** | **OIDC Back-Channel Logout 1.0.** The authorization server POSTs a `logout_token` (with `sid` and `sub`) to every registered client's logout endpoint. The BFF destroys the cookie session; the mobile app clears SecureStore on next foreground. Front-channel logout is **not** relied on — it depends on third-party cookies and a live browser |
| Session management | `sid` claim in ID and logout tokens ties an authorization-server session to BFF and mobile sessions |

### 5. Step-up authentication uses standard parameters, not a custom grant

| Decision | Detail |
|---|---|
| **No bespoke "MFA challenge grant"** | A non-standard grant means every client, every SDK, and every future IdP integration has to learn a dialect we invented, and it re-implements flows the spec already defines |
| Step-up request | The resource server returns **401** with `WWW-Authenticate: Bearer error="insufficient_user_authentication", acr_values="mfa"` (RFC 9470 shape). The client restarts an Authorization Code + PKCE flow with `acr_values=mfa` (or `urn:mace:incommon:iap:silver`-style values as standardized per deployment) and, where freshness matters, `max_age=0` or `prompt=login` |
| Token claims | `acr` (the achieved authentication context) and `amr` (`pwd`, `otp`, `hwk`, `mfa`) are in the ID and access tokens. Sensitive operations assert on `acr`/`amr` and on `auth_time` |
| Where MFA actually runs | In **our** login application, against the tenant database: TOTP, WebAuthn/passkeys, lockout, security-stamp checks ([09 §1](../PythonPlatform/09-security-and-rbac.md)). The authorization server only records and asserts the resulting context |
| Freshness | Operations such as changing MFA enrolment, rotating a service-account secret, or approving an offboarding require `auth_time` within **5 minutes** |

### 6. Login and consent delegation

| Item | Decision |
|---|---|
| Login app | A platform-owned FastAPI + React surface. It receives the authorization server's login challenge, resolves the tenant ([16 §6](../PythonPlatform/16-tenant-lifecycle-and-control-plane.md)), authenticates against that tenant's `app_user`, runs MFA, and accepts the challenge with the subject, `acr`/`amr`, and `tid` |
| Tenant resolution at login | Verified host → tenant, or an explicit tenant key. The platform **never** searches every tenant database by email ([01 §5](../PythonPlatform/01-platform-architecture.md)) |
| Branding | Per-tenant branding lives in the login app, which is why delegation matters — a hosted IdP login page is hard to brand per tenant at this scale |
| Consent | **Skipped (auto-granted)** for first-party clients; required for future third-party clients in an app marketplace |
| Rate limiting and lockout | Enforced in the login app, per tenant and per source ([01 §10](../PythonPlatform/01-platform-architecture.md)) |
| Availability coupling | A login for tenant T requires tenant T's database. A login for tenant U does not — the per-tenant circuit breaker applies ([20 §5.2](../PythonPlatform/20-reliability-dr-and-slos.md)) |
| Local development | A stub authorization server built on Authlib implements the same endpoints so Compose does not require the full component ([15 §3](../PythonPlatform/15-deploy-infra-and-local-dev.md)). It is refused by the production guard |

### 7. Trigger that reverses this decision

Revisit if **any** of these becomes true:

1. Delegated login/consent integration or operating the authorization server costs materially more than the estimate — concretely, more than **4 engineer-weeks** of integration or more than **2 incidents per quarter** attributable to the component.
2. A contract requires per-tenant issuers or per-tenant signing keys at a scale the chosen server cannot serve.
3. The chosen project's certification or maintenance posture lapses.

The reversal target is **Option B with Zitadel**, accepting that the IdP becomes the identity system of record and that `app_user` becomes a tenant-local projection. The reversal target is **not** Option A — if a certified implementation is too expensive to operate, writing one is not cheaper.

## Consequences

- One more deployable component, one more small database, one more thing to back up, patch, and monitor ([20 §7](../PythonPlatform/20-reliability-dr-and-slos.md)).
- The login application is a first-class deliverable and must be planned in Wave B ([06 §4](../PythonPlatform/06-improvements-and-launch-readiness.md)), not treated as a page inside `api`.
- Protocol conformance, security review burden, and CVE response for the OAuth surface move to an upstream project with certification and an active security process.
- Resource servers validate JWTs locally against a cached JWKS — fast, and no token-endpoint dependency on the request path.
- A shared signing key per region is an accepted, documented risk, mitigated by short token lifetimes and the security-stamp path.
- Clients live in the control plane, so tenant admins manage service accounts through a projection rather than owning the registration record. The admin UI must make that distinction invisible.
- ROPC removal is a migration task for any bootstrap script or test that used it; `verify-e2e` logs in through PKCE like a real client ([15 §9](../PythonPlatform/15-deploy-infra-and-local-dev.md)).
- External IdP federation (OIDC JIT, SAML, SCIM — [10 §2](../PythonPlatform/10-base-capability-matrix.md)) becomes a login-application concern plus upstream connector configuration, rather than a protocol-implementation project.
- Mobile must use the system browser (`expo-auth-session`/AppAuth). Embedded webview login is refused.
- [09](../PythonPlatform/09-security-and-rbac.md) lists the password grant as a first-class production grant; that table is being aligned to this ADR.

## Rejected

- **Implementing the authorization server in-process on Authlib.** Owning the protocol surface — PKCE, rotation, reuse detection, revocation, introspection, back-channel logout, discovery, JWKS — is a permanent security liability for a team whose product is not an IdP. Authlib remains in the stack as a library.
- **Keycloak with realm-per-tenant.** It owns the user store (contradicting the tenant database as system of record), and realm-per-tenant does not scale cleanly into the thousands.
- **Zitadel as the v1 choice.** Strong product and genuinely multi-tenant, but it wants to own identity. Retained as the named reversal target.
- **Per-tenant issuers in v1.** Operational cost without a matching isolation gain, given the `tid` check and database-per-tenant.
- **Storing OAuth client registrations in tenant databases.** Makes the token endpoint depend on tenant-database availability.
- **A custom MFA challenge grant.** Non-standard, duplicates `acr_values`/`max_age`, and breaks every standard client library.
- **Long-lived access tokens with a revocation list.** A distributed denylist on the hot path is slower and less reliable than a 15-minute token plus the security-stamp check.
- **Front-channel logout as the primary mechanism.** Third-party cookie behaviour makes it unreliable.
- **Opaque access tokens for user sessions.** Would make every API request an introspection call against the authorization server, putting it on the hot path of every tenant request.
