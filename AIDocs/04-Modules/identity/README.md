# identity

## Purpose

Client accounts. A person registers an organization, verifies their email, and signs in with an email address and a password to get a server-side session. Staff do not use this module: they sign in with Microsoft Entra ID. Decisions are in `AIDocs/03-Architecture/ArchitectureDecisionRecords/ADR-002-accounts-and-tenancy.md`.

## Use cases

| Route | What it does |
| --- | --- |
| `GET /api/v1/auth/terms` | The terms version the form must send back, and the minimum password length. Public. |
| `GET /api/v1/tenants/organization-types` | The seven organization types, each marked medical or not. Public. Served by the tenants module. |
| `POST /api/v1/auth/register` | The six-field form plus accepted terms. 202 for any valid form. |
| `POST /api/v1/auth/organization-invitations/preview` | Takes a token from an invitation sent by staff. Returns the email, organization name, and type, to fill in the form. |
| `POST /api/v1/auth/verify-email` | Takes the emailed token. Marks the email verified and moves the organization to onboarding. |
| `POST /api/v1/auth/resend-verification` | 202 for any address. |
| `POST /api/v1/auth/forgot-password` | 202 for any address. |
| `POST /api/v1/auth/reset-password` | Takes the emailed token and a new password. Ends every session. |
| `POST /api/v1/auth/invitations/preview` | Takes an invitation token. Returns the organization, the invited address, the role, and whether the person must create an account. |
| `POST /api/v1/auth/invitations/accept` | Joins the organization. A person with no verified account also sends a name, a password, and accepted terms. |
| `POST /api/v1/auth/login` | Checks the password and sets the session cookie. Returns the user and their tenants. |
| `GET /api/v1/auth/me` | The same for the current session, or 401. |
| `POST /api/v1/auth/logout`, `/logout-all` | End this session, or every session the person has. |

## Registration

The form has six fields: organization name, organization type, administrator full name, business email, contact phone, password. The person also accepts the terms, and the accepted version and time are stored on the account. `TERMS_VERSION` is in `domain/registration.py`. Change it when the terms change.

One transaction creates the user, the password hash, the tenant, and the owner membership. The tenant gets a UUID, a code such as `CA-7KQ2M9XA`, a slug made from its name, and the status `pending_verification`. Every type except `business` sets `healthcare_enabled`.

The password needs at least 12 characters, an upper-case letter, a lower-case letter, and a number.

**Registering through an invitation from staff.** The form sends the invitation token. The email must be the invited one. The account is created verified and the tenant starts in `onboarding`, and the response says `verified: true` so the page sends the person to sign in. See `AIDocs/04-Modules/tenants/README.md`.

**No answer reveals whether an email has an account.** Registering a known email returns the same 202 and creates nothing. The owner of that address gets an email saying someone tried, or the verification link again if they never verified. Resend and forgot-password also answer 202 for any address. The whole form is validated before the email is looked up, so a validation error cannot be used to probe either.

Limits, counted in the database: five registrations an hour from one address, three account emails an hour to one mailbox, ten account emails an hour started from one address.

## Accepting an invitation

The invitation itself belongs to the tenants module (`AIDocs/04-Modules/tenants/README.md`). This module handles the account side.

- Holding the emailed token proves control of the mailbox, so a new person gets a verified account straight away. The account always uses the invited address, never one the caller supplies.
- A person with a verified account just gains the membership. No password is asked for.
- An account that exists but was never verified is treated as new: the invited person sets the name and the password, and any earlier password stops working. Otherwise someone could register another person's address first, wait for them to be invited, and sign in with the password they chose.
- A bad name or a weak password is refused and leaves the invitation open.

## Email links

The API never puts a token in the outbox. It queues an event that names the user: `identity.verification_requested`, `identity.password_reset_requested`, `identity.duplicate_registration`, or `identity.password_changed`. The worker's handler creates the token and sends the email in one step. If sending fails, the token is rolled back and the event is retried.

A token is 256 random bits. The database stores its SHA-256 hash. A verification link lasts 24 hours and a reset link lasts 1 hour. Each works once, and a newer link of the same kind retires the older ones.

The link carries the token after `#` (`/verify-email#token=...`), so it is not sent to the web server and does not reach an access log. The page reads it in the browser and posts it to the API.

Links start with `CONNECT_WEB_BASE_URL`. Set it on the worker.

An account that never verifies is deleted after `CONNECT_UNVERIFIED_SIGNUP_DAYS` (default 7), together with the organization it opened.

## Sign-in rules

- **Passwords** are hashed with argon2id. A hash made with older settings is replaced at the next sign-in.
- **One answer for every failure.** An unknown email, a wrong password, and a disabled account all return `invalid_credentials`, and each costs one password verification, so timing does not reveal which emails exist. Only a correct password on an unverified account returns `email_not_verified`.
- **Throttling.** Five failures for one email in 15 minutes lock sign-in for that email. Twenty failures from one address lock that address. A password reset lifts the lock on that email. The failed attempt is committed before the error is returned.
- **Sessions.** The cookie holds a random 256-bit token. The database holds only its hash. A session ends 12 hours after sign-in, or after 30 minutes without a request, or when it is revoked. The scheduler deletes sessions and expired tokens after 30 days.
- **Cookie.** HttpOnly, SameSite=Lax, Path=/. Outside local development it is Secure and named `__Host-connect_session`, which stops another subdomain from setting it. Locally it is `connect_session`.
- **Requests from other sites.** A state-changing request must carry an `Origin` listed in `CONNECT_CORS_ORIGINS`. This applies to every route in this module, and to every other route that relies on the cookie, through `get_principal`.

Settings: `CONNECT_SESSION_LIFETIME_HOURS`, `CONNECT_SESSION_IDLE_MINUTES`, `CONNECT_LOGIN_MAX_FAILURES`, `CONNECT_LOGIN_WINDOW_MINUTES`, `CONNECT_WEB_BASE_URL`, `CONNECT_UNVERIFIED_SIGNUP_DAYS`.

## How a request gets its principal

`get_principal` tries, in order: the session cookie, local development headers, a staff Entra token. For a cookie it calls the `SessionAuthenticator` port in `platform/auth`, which this module implements. The principal's tenant list is read from `tenant_memberships` on every request, so removing a membership ends that access on the next request.

The tenants module provides the membership lookup and the organization registrar through ports in `platform/tenancy/directory.py`. The two modules do not import each other. An import contract enforces it.

## Tenant data

None. `users`, `user_credentials`, `user_sessions`, `user_tokens`, and `auth_events` are account data with no tenant id and no row-level security. Only this module reads them.

Two migrations change tenant policies for this module:

- `20261116_0005`: a signed-in person may read their own rows in `tenant_memberships`, through `app.user_id`.
- `20261116_0006`: the `registration` session kind, used by sign-up, verification, and password reset before anyone is signed in. It can create one tenant that is pending verification, add its creator as owner, move that tenant to onboarding, and queue a platform event. It can read no tenant and no one else's membership.

`tenant_memberships.user_id` has no foreign key to `users` yet, because local development principals are not accounts.

## Events

Outbox: the four `identity.*` events above, each carrying only a user id.

`auth_events` records `invitation_accepted`, `register_attempt`, `account_registered`, `account_email`, `email_verified`, `password_reset`, `login_succeeded`, `login_failed`, `login_throttled`, `login_unverified`, `logout`, and `logout_all`, with the user id when known and hashes of the email and the caller address. It never holds a password or a token.

## Web pages

In `frontend/apps/web/src/features/auth`: `/register`, `/verify-email`, `/login`, `/forgot-password`, `/reset-password`, `/accept-invite`. `api.ts` is the only file that calls these routes.

- The page holds no token. Every call sends the cookie with `credentials: "include"`, and nothing is written to local or session storage.
- The emailed token is read from the address once and removed from the address bar and the history entry before the request is made.
- `/app` sits behind `RequireSession`, which asks `GET /auth/me`. It only decides what the browser shows. The API enforces access.
- The session is not requested on the marketing pages, only when a page needs it.
- After sign-in the person returns to the `/app` path they asked for, never to an address outside `/app`.

## Not built yet

- Playwright tests for these pages. The flow was checked by hand in the preview build.
- Real Terms of Service and Privacy Policy pages for the form to link to.
