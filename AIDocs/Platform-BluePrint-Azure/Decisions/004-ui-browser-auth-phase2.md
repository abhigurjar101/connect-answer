# UI browser authentication (Phase 2)

**Status: Decided** for Phase 2 dev and test. Production browser sessions are [decision 006](./006-production-browser-session.md).

## Chosen for Phase 2

First-party SPA session against existing Users APIs:

- `POST /api/v1/auth/login`
- `POST /api/v1/auth/refresh`

with `X-Tenant-Key` from public runtime config.

Token handling:

- Access token: **in-memory only**
- Refresh token: **sessionStorage** (tab-scoped; not `localStorage`)
- Logout and tenant switch clear memory, sessionStorage session keys, and TanStack Query caches
- Cross-tab logout via `BroadcastChannel`

A new tab starts signed out. `sessionStorage` is not shared, and a `login` broadcast is ignored because the other tab has no refresh token to use. Logout is broadcast, and each tab clears its own session. Production cookie sessions (decision 006) share one HTTP-only cookie, so a new tab is already signed in, and a login or logout in one tab updates the others.

## Rejected for Phase 2

- Adding a BFF host without an explicit confirmation (feature-delivery stop list)
- Storing access or refresh tokens in `localStorage`
- Treating UI permission gates as the security boundary

## Next

When the team confirms a BFF (or registers a public Auth Code + PKCE client), replace this adapter behind `@nextgen-ui/auth-core` without rewriting feature screens.
