# 008 — Front-end telemetry port

**Status: Decided** (2026-11-05).

Closes audit finding B8 ([20](../UIArchitecture/20-external-reference-audit.md)).

## Decision

`@nextgen-ui/telemetry` is the sink. `reportError`, `reportVital`, and `setContext` redact fields whose names match token, password, authorization, cookie, otp, or secret. The built-in recorder keeps a short in-memory list and, when a same-origin beacon path is set, sends the redacted event there. It does not send to a vendor SDK.

`web-vitals` reports LCP, INP, and CLS through `reportVital`. The route error boundary and the app error boundary call `reportError`.
