"""Business capabilities.

Each module is split into `domain`, `application`, `infrastructure`, `api`, and `tests`.
Domain code does not import frameworks. Application code does not import FastAPI or SQLAlchemy.
Modules depend on `connect.integrations.ports`, not on vendor packages.

`tenants` is implemented. `concierge` is the public website chat and stores nothing.
Create the others when their first use case is ready:

- `brain` — company profile, knowledge, and facts for one tenant
- `employees` — hired AI employees, the duty catalog, and duty state
- `contacts` — customers and patients, consent, do-not-contact, and contact limits
- `calls` — Service employee calls, transcripts, and outcomes
- `outreach` — Sales employee leads and email, text, and chat plays
- `billing` — payment reminders, coverage checks, claims, and prior authorization
- `intake` — documents, referrals, and paperwork checks
- `workqueue` — "Needs you" tasks, handoffs, and approvals
- `workflows` — client-built workflows assembled from proven blocks
- `plans` — subscriptions, usage counting, and FluidPay
"""
