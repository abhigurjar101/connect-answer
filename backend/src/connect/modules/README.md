"""Business capabilities.

Each module is split into `domain`, `application`, `infrastructure`, `api`, and `tests`.
Domain code does not import frameworks. Application code does not import FastAPI or SQLAlchemy.
Modules depend on `connect.integrations.ports`, not on vendor packages.

`tenants` is the tenant registry, organization setup, and invitations. `concierge` is the public website chat. `identity` is client accounts,
sign-in, and sessions. `plans` is subscriptions, the card on file, and the monthly FluidPay
charge. `outreach` is Sam, the Sales employee: hiring it, its settings, leads, and the email.
It does not send yet.
Create the others when their first use case is ready:

- `brain` — company profile, knowledge, and facts for one tenant
- `employees` — hired AI employees, the duty catalog, and duty state
- `contacts` — customers and patients, consent, do-not-contact, and contact limits
- `calls` — Service employee calls, transcripts, and outcomes
- `billing` — payment reminders, coverage checks, claims, and prior authorization
- `intake` — documents, referrals, and paperwork checks
- `workqueue` — "Needs you" tasks, handoffs, and approvals
- `workflows` — client-built workflows assembled from proven blocks
"""
