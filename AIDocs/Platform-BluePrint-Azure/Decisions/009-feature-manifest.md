# 009 — Feature manifest and shared directory screens

**Status: Decided** (2026-11-05).

Closes audit findings B1 and B2 ([20](../UIArchitecture/20-external-reference-audit.md)).

## Decision

A portal route is a route object from `@nextgen-ui/route-manifest`. One feature array carries the path, the lazy page, the permission, the breadcrumb handle, the nav item, and the command. Apps do not wrap a catch-all route around descendant `<Routes>`.

Shared directory screens live in `@nextgen-ui/feature-directory`. `main-web` and `admin-web` import that package. The architecture check fails when one app imports the other.
