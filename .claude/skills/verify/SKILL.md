---
name: verify
description: Runs the Connect Answer verify gate (ruff, format, pyright, import contracts, pytest, migration checks, OpenAPI drift, UI gate) for the areas a change touches, then reports the merge lane. Use before every commit, before saying a change is done, and before opening a pull request. Not needed for a change that only touches Markdown.
---

# Verify

The gate that judges the work. Run it; never describe a change as done, passing or ready without its output.

## Run

From the repository root:

```bash
uv run --frozen python scripts/factory/verify.py            # full gate vs origin/main (branch + uncommitted)
uv run --frozen python scripts/factory/verify.py --quick    # fast: changed Python files only
uv run --frozen python scripts/factory/lanes.py             # the merge lane and why
```

The script chooses checks from the changed paths:

| Changed | Checks |
|---|---|
| Python, `pyproject.toml`, `uv.lock` | ruff, ruff format, pyright, lint-imports, pytest `-m "not migration"`, OpenAPI drift |
| `database/**` | released migrations unchanged, migration tests (need a database) |
| `ui/**` | `tools/verify-ui.ps1` |

## Database tests

They need `CONNECT_TEST_DATABASE_URL` (start one with `scripts/setup/test-db.ps1 start`). Without it they are **skipped, not passed**. Say so in the report: "database tests skipped locally; CI runs them". For red-lane changes (tenancy, billing, migrations, identity), start the test database and run them.

## When it fails

1. Read the failing step. Fix the cause in product code or in the test you wrote for this change.
2. Never weaken a check to pass: no `# type: ignore`, `noqa`, skipped test, loosened row-level security, or edited protected test (see `.ai/factory/lanes.toml` `[protected]`) unless the user agrees.
3. If the failure is not from this change, tell the user and name the failing check.
4. At most two fix rounds on the same failure, then stop and report what you tried.

## Report

End with the summary block the script prints (PASS/FAIL per check, skipped notes, lane). Put the lane in the pull request description.
