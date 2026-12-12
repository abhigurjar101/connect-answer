# UI client cache policy

**Status: Decided** for the policy. Package names appear when Phase 2–3 land.

## Chosen

- TanStack Query in-memory cache is the default for API and reference data.
- Persistence (`localStorage` / IndexedDB / Query persister) only for an **allowlist**, with schema version, TTL, and tenant/user scoping.
- Server user-settings API is authoritative for saved grid views and cross-device preferences.
- Logout and tenant switch clear sensitive and tenant-scoped client state.
- Permissions may be cached in memory for UX only; the API remains authoritative.
- Never store access tokens, refresh tokens, passwords, OTPs, prompts, OCR, completions, or patient identifiers in browser storage.

## Rejected

- Persisting every query by default.
- Using `localStorage` for OAuth tokens.
- Letting each feature invent its own cache keys and TTLs.
- Treating WebSocket/push payloads as durable business state.

## Detail

[15-ui-platform-contracts.md](../UIArchitecture/15-ui-platform-contracts.md)
