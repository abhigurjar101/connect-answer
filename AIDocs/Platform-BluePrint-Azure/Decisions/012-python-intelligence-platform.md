# 012 — Python Intelligence Platform (PIP) ownership

**Status: Decided** (2026-11-07).

## Decision

Name the in-repo Python sidecar (`workers/ai-python/`) the **Python Intelligence Platform (PIP)** home for reusable OCR, vision, document intelligence, embeddings, and future NLP / ML capabilities.

Ownership rule:

> If a feature is fundamentally about business transactions, ownership, authorization, or enterprise application state, implement it in **.NET**. If it is fundamentally about interpreting, processing, transforming, searching, or generating unstructured information using AI/ML/data-science capabilities, implement it in **Python**.

Tools remain packages under `workers/ai-python/app/` (modular monolith). Split into independently scaled services only when measured need justifies it. .NET consumes capabilities through versioned HTTP (and later messaging) contracts — never by reimplementing RapidOCR / vision / ML engines in C#.

## Rejected (this decision)

- Renaming the tree to `python-platform/` in this change
- Building a full tool registry / execution engine / Python RabbitMQ / Mongo / Redis stack before the first high-value tools prove useful
- Duplicating document-intelligence engines in .NET
- Agents hardcoding individual Python implementation classes (future agents must use approved adapters over registered tools — registry itself is **Open** / later)

## Consequences

- New OCR / document / AI / NLP work defaults to Python ([011](./011-python-ai-worker.md) still owns location and transport)
- .NET remains authoritative for identity, tenancy, RBAC, SoR data, outbox, storage keys, and job orchestration metadata
- HTTP and durable storage stay metadata-only: no prompts, OCR text, completions, OTP, tokens, or patient identifiers
- Capability catalogue (later tools): [ocr-roadmap-backlog.md](../Features/PythonAiWorker/ocr-roadmap-backlog.md)
- Feature design: [PythonAiWorker](../Features/PythonAiWorker/design.md)
