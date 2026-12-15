# 006 — Production browser session: BFF with HTTP-only cookies

**Status: Decided** (2026-11-04) for the production mode. The phases below are **Open** until each is confirmed.

Closes audit finding A7 ([20](../UIArchitecture/20-external-reference-audit.md)) for the choice of mode. Replaces the Phase 2 SPA session for production only. Decision 004 stays the dev and test adapter.

## Decision

Production browser sessions use a **backend-for-frontend (BFF)** host. The browser holds an HTTP-only, `Secure`, `SameSite` session cookie. The BFF holds the OpenID Connect tokens server side and forwards API calls with the access token. Access and refresh tokens never reach `sessionStorage`, `localStorage`, or JavaScript.

Feature code does not change. `@nextgen-ui/auth-core` hides the mode, as decision 004 requires.

## Must be true before production

| Requirement | Source |
|---|---|
| CSRF protection on every state-changing request (anti-forgery token or a custom header the BFF checks) | [14](../UIArchitecture/14-ui-security-and-privacy.md) CSRF row |
| Cookie flags: `HttpOnly`, `Secure`, `SameSite=Lax` or stricter, host-only, short idle timeout | [05](../UIArchitecture/05-authentication-and-sessions.md) |
| Logout clears the cookie and revokes the refresh token | [05](../UIArchitecture/05-authentication-and-sessions.md) |
| Return URL allowlist (same origin, relative path, query kept) | [14](../UIArchitecture/14-ui-security-and-privacy.md), audit B10 |
| Content security policy from A6 on the portal host | [17](../UIArchitecture/17-ui-deployment-and-operations.md) |
| Tenant and permission checks stay on the API. The BFF does not grant permissions | [004](./004-ui-browser-auth-phase2.md) |

## Backend impact (confirmed by the decision, phases still need confirmation)

- A new BFF host project under `src/Hosts/`. Stop-list item in [02](../Guidelines/02-feature-delivery.md).
- A confidential OpenIddict client for the BFF, with Authorization Code and PKCE, registered for the portal redirect URIs.
- A sign-in page for the authorization request. The API currently exposes `connect/authorize` (see `FrameworkSecurityExtensions`) but no interactive sign-in page. Where that page lives is **Open** (phase 1).

## Phases (each needs its own confirmation)

1. **Sign-in and session.** Confidential client, sign-in page, cookie session, `/bff/session` (who am I), logout. No API forwarding yet. **Landed 2026-11-04** in `src/Hosts/Bff` (18 BFF tests passed). Details: [BffSession design](../Features/BffSession/design.md). Phases 2 to 4 stay Open.
2. **API forwarding.** `/api/*` proxy with the access token attached server side, refresh handled by the BFF, and CSRF check. **Landed 2026-11-04.** The CSRF check for forwards is the `X-NextGen-Bff: 1` header. HTML sign-in and logout keep the antiforgery cookie. Details: [BffSession design](../Features/BffSession/design.md).
3. **Portal switch.** `auth-core` uses the cookie adapter in production builds. The SPA adapter stays for dev and test. **Landed 2026-11-04.** Dev, test, and mobile stay on the SPA adapter. Details: [BffSession design](../Features/BffSession/design.md).
4. **Acceptance.** Signed-in walk on main-web and admin-web through the BFF, plus the multi-tab and logout gaps in audit B11. **Landed 2026-11-05.** Cookie sessions are shared across tabs. The SPA adapter stays tab-scoped (decision 004). Details: [BffSession design](../Features/BffSession/design.md).

## Phase 1 choices (confirmed 2026-11-04)

- **Decided:** the sign-in page is hosted by the BFF, which posts to Users auth.
- **Decided:** the BFF is an ASP.NET Core minimal host under `src/Hosts`, matching the API stack.
- **Decided:** `connect/authorize` uses OpenIddict passthrough, so a bearer can authorize the code. This changes the API authorize endpoint (approved as the stop-list item).
- **Decided** (2026-11-05): the idle timeout is `Bff:IdleTimeoutMinutes` (1 to 120). The default is 20.
- **Decided** (2026-11-04): BFF login does not issue a loopback refresh token (`issueRefreshToken: false`). SPA login still does.
- **Decided** (2026-11-05): `Bff:KeyRingPath` shares Data Protection keys and the refresh lock. `Bff:KnownProxies` is the only source of forwarded headers. Sign-in posts are rate limited. The cookie stays `SameSite=Lax`. See [design open items](../Features/BffSession/design.md#open-items).
- **Decided** (2026-11-05): `Bff:TenantKeys` lists the tenants sign-in may choose. Display claims come from `GET /api/v1/auth/session`. `Bff:RedirectUri` must match the API client registration and is not set in production `appsettings.json`.
