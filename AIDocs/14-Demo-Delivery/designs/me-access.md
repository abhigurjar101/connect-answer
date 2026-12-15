# GET /auth/me/access: the signed-in person's access snapshot

Status: **approved**, 2026-12-15. Lane: red. This is slice 2 of the authorization base (`AIDocs/architecture/authorization-base.md`, D49), which holds the rule and the caching. It is part of kickoff task G3, and it unblocks Mahesh's M3 menu. The rest of G3 (the audit writer, PHI read logging, the history API and the branch-scope helper) is designed separately.

## The endpoint

`GET /auth/me/access`, next to `/auth/me`. The browser reaches it through the BFF proxy as `/bff/api/auth/me/access`.

- **No parameters:** the organization and the person come from the platform token (D30), never from the browser.
- **401** without a single-organization token, like `/auth/me`.

```json
{
  "tenant_id": "0192f0c4-…",
  "role": "admin",
  "permissions": {
    "contacts.see": "write",
    "contacts.change": "write",
    "orders.see": "read"
  },
  "refresh_seconds": 30
}
```

- **`permissions`:** every functionality the person holds at read or write, decided by the D49 rule:
  - a feature switched off, a retired functionality, a deny, or no grant at all is simply absent;
  - the words `"read"` and `"write"` are the ones the person-access API (D36) and `useClassicAccess` already use.
- **`refresh_seconds`:** how often the UI re-asks while in use (blueprint 01 §8).
- **No modules for now.** Organization modules are not yet tied to features (D49, "Later"). They will be added as an extra field, which won't break the UI.
- **No PHI or tokens.** The role is the only personal fact in it.

## In the UI

- `useClassicAccess` reads this instead of the people-administration API, so every member gets their real permissions, not "show everything".
- The patient index and the order index use it as D49 §6 lists.
- Mahesh's menu mocks this shape until slice 2 lands.

## Tests

- **Database:** the route against a real tenant database, covering:
  - a deny beating a role's write;
  - a retired functionality;
  - a feature switched off;
  - 401 without a token;
  - each organization reading only its own database.
- **Agreement:** for every code returned, `require_permission` agrees with the level.
- **OpenAPI:** export `contracts/openapi.json` with `AccessResponse`, so M3 can generate its mock from it.
