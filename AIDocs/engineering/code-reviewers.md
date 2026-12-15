# Code reviewers

Branch policies carry the required reviewers. Use these areas when a change needs a named owner:

| Area | Review focus |
| --- | --- |
| Auth and Entra | `backend/src/connect/platform/auth` |
| Tenancy and RLS | `platform/tenancy`, `platform/persistence`, RLS on the control-plane transitional tables (`database/control_plane`) |
| Migrations | `database/control_plane`, `database/platform`, `database/tenant` |
| Security policy | `platform/security`, `AIDocs/architecture/security.md` |
| Billing and plans | future `modules/billing` and `modules/plans` |

Replace the focus column with people when the team assigns owners.
