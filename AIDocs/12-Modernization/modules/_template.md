# <Module name>: gap analysis

**Status:** draft | reviewed | decided · **Date:** YYYY-MM-DD · **Author:** · **Reviewer:**

## Summary

One paragraph: keep, rebuild in place, or rebuild from scratch, and why. The main risk.

## Scope

What the module covers in the old system, and what is in and out of scope for this pass.

## Old system

- Backend: projects, services, controllers, jobs (file paths in `MyOfficeAnswer`).
- Database: tables, procedures, views (`DBManagement`), with column counts.
- UI: Angular areas and screens (`AngularUI/src/app/main/<area>`).
- Tenant settings that change behaviour (`ClientSettingTypes` keys).
- Known pain points: client complaints, bug analyses, AIDocs notes.

## New system today

- Backend module(s) under `backend/src/connect/modules/`, size, largest files.
- Tables and migrations.
- Screens (`ui/apps/main-web`), classic or new look.
- Tests and what they prove.

## Gaps

### Schema

| Old table | New table | Status (mapped, partial, missing, new only) | Notes |
|---|---|---|---|

Percentage of old columns with a typed home. Columns deliberately dropped.

### Business rules

| # | Rule | Old location | New location | Status (same, improved, different, missing) |
|---|---|---|---|---|

### Blueprint compliance

Module layout, async, tenancy, permissions (`needs`), branch scoping, concurrency tokens, audit, events, PHI handling, time zones.

### Security and permissions

Route coverage, record scoping, module gating, AI tool permissions, UI menus and cards.

### Expectations

Which items in [expectations.md](../expectations.md) this module must deliver, and whether it does.

## Decision

Keep, rebuild in place, or rebuild. Add the decision to [decisions.md](../decisions.md).

## Plan

Tasks, owners, dependencies, estimate in developer-days, definition of done.

## Data migration

Mapping from MySQL, keys, status codes, sealing, reconciliation checks.

## Open questions
