---
name: invariant-scenario
description: Writes protected invariant scenario tests for Connect Answer from the spec, not from the implementation - tenant isolation, PHI never logged, sealed fields, immutable migrations, permission checks on routes, audit chain, money posting. Use when acting as the test-author, before red-lane work starts, or after an incident to lock the lesson in.
---

# Write an invariant scenario

Invariant tests judge the implementer, so the implementer may not edit them. They live in protected folders (`.ai/factory/lanes.toml` `[protected]`):

- `backend/tests/invariants/` - new scenario tests (create it with a `README.md` on first use)
- `backend/tests/isolation/`, `architecture/`, `migration/`, `contract/` - existing gates

## Inputs

Only the requirement, acceptance criteria and docs (AGENTS.md, blueprint decisions, module notes). Do not read the implementation branch's diff: a test written from the code checks the code against itself.

## Invariants to cover (grow this list)

| Invariant | Source |
|---|---|
| A principal of tenant A never reads or writes tenant B's database | ADR-002, AGENTS.md |
| A tenant id from the browser is never authority; it is checked against the principal | AGENTS.md |
| Control-plane transitional tables keep row-level security; the app role cannot bypass it | D20 |
| Released Alembic revisions never change; `downgrade()` raises | ADR-007 |
| Every client route of an organization declares a permission (`needs(code, level)`) | D35 |
| Sealed fields (`tenant_profiles.tax_id`, `app_user.phone`, later more) are never stored or logged in plain text | D38 |
| The audit log is insert-only and its hash chain verifies | D37 |
| Logs pass through redaction: no PHI or secret keys in structured logs | AGENTS.md, `.ai/rules/phi.md` |
| `CONNECT_AUTH_DEV_BYPASS` has no effect unless `CONNECT_ENV=local` | AGENTS.md |
| Billing postings balance; a payment is applied once (idempotency) | billing module |

Check first whether an existing test already covers the invariant; extend it instead of duplicating.

## Writing

- One invariant per test file, named `test_<invariant>.py`, with a docstring quoting the rule and its source.
- Behaviour through public entry points (API, application service), not private helpers.
- Synthetic data only. Database tests use the fixtures in `backend/tests/conftest.py`.
- A scenario for work not built yet is marked `@pytest.mark.xfail(strict=True, reason="<work item>")` so it flips to a failure when the work lands and someone must remove the mark.
- Run `uv run --frozen pytest backend/tests/invariants -q` and the `verify` skill.

Changing a protected test is red lane: the PR says why the old test was wrong.
