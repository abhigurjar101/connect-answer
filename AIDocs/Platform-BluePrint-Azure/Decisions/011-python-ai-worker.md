# 011 — Python AI worker alongside .NET

**Status: Decided** (2026-11-07).

## Decision

Keep the Next Gen **.NET** modular API + **React** `ui/` as the application platform. Add an in-repo **Python sidecar** under `workers/ai-python/` for AI / ML / OCR-style workloads, called through `src/Integration/PythonAiWorker` (SampleProvider shape).

## Rejected

- Rewriting the backend to Python
- A separate sibling Python repo for v1
- Loading unused `src/AI` hosts in this decision
- Switching portals from React to Angular/Vue/Svelte

## Consequences

- Dual-runtime ops (Compose / images) only for the Python worker
- Product HTTP contracts stay on .NET; UI does not call Python directly
- Storage rules apply to the worker: no prompts, OCR text, completions, OTP, tokens, or patient identifiers persisted
- Feature detail: [PythonAiWorker](../Features/PythonAiWorker/design.md)
- How they talk / DX: [python-ai-worker topic](../Guidelines/topics/python-ai-worker.md); skills `add-python-ai-call`, `python-ai-sidecar`
- Research: [stack](../Research/2026-11-07-dotnet-vs-python-and-frontend-stack.md), [integration patterns](../Research/2026-11-07-dotnet-python-integration-patterns.md)
