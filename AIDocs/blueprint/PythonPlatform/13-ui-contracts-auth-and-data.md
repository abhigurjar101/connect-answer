# 13 — UI contracts: auth, API, cache, realtime, files, jobs

**Status: Decided** (2026-11-17). Parent: [11](./11-frontend-architecture.md). Backend RBAC: [09](./09-security-and-rbac.md).

Features must not invent parallel mechanisms for these concerns.

---

## 1. Authentication and session UX

| Mode | When |
|---|---|
| BFF cookie session (HTTP-only) | **Must** for every web portal — not a deployment option ([09 §1](./09-security-and-rbac.md), [10 §2](./10-base-capability-matrix.md)) |
| SPA token adapter | **Dev and mobile only.** Production web never holds a token in browser storage |

### Must-have UX

- Sign-in, sign-out, session expiry → re-auth  
- Refresh rotation handled by Bff/auth-core (multi-tab safe)  
- MFA authenticator step-up; passkey UI when WebAuthn APIs exist  
- Forgot/reset/verify/invite landing flows  
- Inactive/stamp mismatch → clear session and re-login  

### Mobile

- Expo SecureStore for refresh material only  
- Biometric unlock **Application-specific** later  

### Tenant selection and switching (**Must**)

Login requires an explicit tenant; the platform never searches every tenant database by email ([01 §5](./01-platform-architecture.md)). The UI is what makes that tolerable.

| Case | Behaviour |
|---|---|
| Custom domain | A verified host resolves the tenant server-side. The sign-in page shows the tenant's branding and **does not** ask for a key |
| Shared domain | The sign-in page asks for the tenant key first, then credentials. The resolved tenant name is shown before the password is typed, so a user knows where they are signing in |
| Remembered tenant | The last successful tenant key is kept in a non-sensitive local preference and pre-filled, with a visible "use a different workspace" escape. It is a convenience, never an authorization input |
| Multi-tenant user | A person with accounts in several tenants picks one per session. Switching is a **full session change**: sign out of the current tenant, clear every query cache, lookup cache, branding token, and permission snapshot, then sign in again. There is no partial switch and no shared cache across tenants |
| SSO home-realm discovery | The user may enter an email address; the server maps its **domain** to a tenant and its IdP, and redirects. Mapping is server-side configuration, not a client lookup table |

**Enumeration safety:** an unknown tenant key and a known-but-inactive tenant return the **same** generic response and take comparable time. The UI shows one message ("that workspace could not be opened") for both. A tenant-key field must never become a customer-list oracle.

---

## 2. API client and data fetching

| Piece | Rule |
|---|---|
| Codegen | From FastAPI OpenAPI → `@nextgen-ui/api-contracts` + transport via `api-client` mutator |
| TanStack Query | Default server state; keyed by tenant + operation + params |
| Errors | Typed `ApiError`; retry only idempotent/safe ops; map **400** (field errors), 403, 404, 409, 429 to UX |
| Resilience | Timeout, abort on navigate, correlation id header when API provides it |
| No scattered `fetch` | Features call generated clients / query hooks |

**Validation is 400, not 422.** The Api normalizes FastAPI's default `RequestValidationError` into the `ApiResponse` envelope with HTTP 400 and a documented field-error list ([01 §7](./01-platform-architecture.md)). The forms kit maps that one shape into form state. There is no second 422 path to handle, and a 422 arriving at the client is a server bug, not a UI case.

Breaking API changes → new `/api/v{n}`; regenerate clients; compatibility gate in CI.

### Client version and minimum supported version

| Piece | Rule |
|---|---|
| Request header | Every client sends `X-Client-Version` (semver of the app build) and `X-Client-Platform` (`web` \| `ios` \| `android`) on all API calls |
| Server check | The Api compares against a configured minimum per platform. Below it, the response is a distinct status the client can branch on — **403** with a reserved error code (`client_version_unsupported`) and the minimum version in the body. It is deliberately not 400, so it is never confused with a validation failure |
| Web | A too-old web build means a stale tab: the shell prompts a reload, which fetches the current bundle |
| Mobile | The app shows a **blocking upgrade screen** with a store link and no dismiss path. Nothing else in the app is reachable until the build is updated |
| Deprecation window | A retired API version keeps serving for a stated window after its successor ships (default: two minor releases or 90 days, whichever is longer), returns a `Deprecation` and `Sunset` header for that whole window, and is announced before, not at, removal |
| OTA vs store build | JavaScript-only changes ship over the air. Any change to native modules, permissions, the Expo SDK, or the minimum-version contract itself requires a **store build** — an OTA update must never be the thing that tries to satisfy a new native requirement |

Mobile release mechanics: [15 §2](./15-deploy-infra-and-local-dev.md).

---

## 3. Client cache and lookups

Package: `cache-policy` owns keys, TTLs, persistence allowlist, logout/tenant cleanup.

| Layer | Use |
|---|---|
| TanStack Query memory | Default |
| IndexedDB (allowlisted) | Large non-sensitive reference data only |
| `localStorage` | Tiny presentation prefs (theme, density) — **never tokens** |
| `sessionStorage` | Ephemeral per-tab UI |
| SecureStore | Native small credentials |
| Server settings/views APIs | Authoritative cross-device prefs |

Lookup key shape: `['reference', tenantId, locale, namespace]`.  
Clear on logout and tenant switch. Never submit blindly on lookup failure.

### Default freshness

| Data | Policy |
|---|---|
| Reference lists | staleTime 30–60 min (tune) |
| Statuses / config | 5–15 min; invalidate on admin mutation |
| Permissions | Session + refresh events; re-fetched at least every **30 s** of active use so the client never lags the server snapshot by more than the server's own staleness budget ([09 §5](./09-security-and-rbac.md)); **never** persisted to disk |
| Branding | 5–30 min; tenant-scoped |
| Grid rows | Short-lived; no persist |
| Dashboard counters | Invalidate + poll fallback |
| Notification unread | Event + after mark-read; server authoritative |

---

## 4. Notifications and realtime

| Channel | Role |
|---|---|
| Toast | Transient feedback |
| In-app center | Durable server items, unread, mark-read, deep links |
| WebSocket (FastAPI, [02 §2.5](./02-tech-stack-python-postgres-react.md)) | Soft-ping; invalidate queries |
| Poll fallback | **Required** when realtime ships |
| Mobile push | Signal only → re-fetch |

On disconnect: show reconnecting; on reconnect re-fetch counters/lists; dedupe events; never assume a missed message left UI correct.

---

## 5. Files

Shared upload/download: progress, cancel, retry, size/type gates, safe preview.  
Large files: signed URL / streaming from API.  
Server validates content-type, size, and permission.  
UI never invents storage paths.

---

## 6. Long-running jobs and bulk ops

| UX | Rule |
|---|---|
| Start job | Show accepted + job id |
| Progress | Poll/status API or realtime invalidate |
| Export-all | Job-based; not a giant sync download on the request thread |
| Bulk | Confirm; show partial success; link to failed rows when API provides |

---

## 7. Feature flags (client)

- Fetch server-authoritative flags.  
- May hide navigation or beta panels.  
- **Never** replace RBAC gates or API permission checks.

---

## 8. Telemetry (frontend)

- Feature name, route, performance marks, error boundary codes.  
- **Never:** tokens, passwords, OTP, PHI, OCR text, raw PII in event props.  
- RUM vendor **Open**; hooks exist regardless.

---

## 9. Tenant branding

- Tokens overlay (colors/logo) from settings API. A tenant supplies one brand color; the accent ramp is **derived** from it and contrast-checked against WCAG AA in both themes ([14 §1a](./14-design-system-and-quality.md)).  
- Presentation only — not authorization.  
- Cache tenant-scoped; purge on switch.

---

## 10. Timezone and formatting

Every user-visible date, time, number, and currency goes through the shared formatting helper. A feature that calls `toLocaleString` or builds a date string by hand has created a bug that will only show up for a user in another timezone.

### Display timezone resolution order

1. `user_display_preference.time_zone` — the user's explicit choice ([05a §13](./05a-module-table-contracts.md))
2. The tenant default timezone from settings
3. The browser's `Intl.DateTimeFormat().resolvedOptions().timeZone`

The resolved zone is shown in the UI wherever a time is ambiguous (audit lists, schedules, delivery logs) so a reader always knows which clock they are reading. Mobile uses the same order with the device zone in position 3.

### Rules

| Rule | Detail |
|---|---|
| Transport is UTC | The API sends and receives `TIMESTAMPTZ`/ISO-8601 UTC instants. The client converts only for display |
| Date-only business values | A value that is a **calendar date** (date of birth, invoice date, effective date) is transported as `YYYY-MM-DD` and never as an instant. Pushing a date-only value through a timezone conversion is how it becomes the previous day for half the users |
| Formatting | `Intl` / ICU message formatting through the shared helper, with the active locale from the i18n catalogue ([14 §7](./14-design-system-and-quality.md)) |
| Relative times | "2 hours ago" is computed against the server-supplied instant, with the absolute value available on hover or long-press |
| Input | Date and time pickers submit the user's intent in the resolved display zone and the client converts once, at the edge |
| Server-rendered output | Exports, scheduled reports, and emails are formatted server-side using the recipient's preference, not the requesting user's |

---

## Neighbor

- Patterns: [12](./12-ui-apps-packages-and-patterns.md)  
- Security backend: [09](./09-security-and-rbac.md)
