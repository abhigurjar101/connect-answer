> **Status: Observed.** External ChatGPT input received 2026-12-12, kept verbatim for reference. It binds nothing; what was accepted from it is recorded in [the decided guide](../2026-12-12-agentic-software-factory.md) (sections 5.3, 5.6 and 6.1).

# Agentic Software Factory — Architecture and Implementation Plan

**Status:** Proposed foundation  
**Date:** 12 December 2026  
**Product context:** Rental SaaS platform  
**Technology stack:** .NET, SQL Server, Expo  
**Operating model:** Solo founder, Windows-first development

---

## 1. Executive recommendation

Build a **repository-native, Claude-powered, workflow-driven, human-governed software factory**.

The objective is not to create an autonomous AI company with a hierarchy of agents. It is to establish a reusable engineering foundation that helps one founder plan, build, test, review, and maintain a growing SaaS product.

The factory should mature alongside the product. It should be capable of supporting additional modules, services, and development workflows without requiring a new orchestration platform every time the product grows.

The central principle is:

> Automate repeatable engineering work. Keep product decisions, architectural authority, risk acceptance, and production accountability with the founder.

Use Claude Code as the initial execution environment, existing repository documentation and skills as the knowledge base, GitHub Actions as the verification system, and human approval as the final delivery authority.

Do not build a large autonomous-company setup or a custom orchestration platform at this stage.

## 2. The factory architecture

The factory should have five conceptual layers.

### Layer 1 — Product owner

**The founder remains the product owner and final authority.**

Responsibilities:

- Define product direction and priorities.
- Approve requirements and acceptance criteria.
- Make important domain and architecture decisions.
- Set risk tolerance.
- Approve high-risk implementation plans.
- Approve merges and production releases.
- Decide when the factory itself should evolve.

The factory should reduce execution effort, not transfer product ownership to agents.

### Layer 2 — Factory coordinator

The coordinator manages engineering work from intake to completion.

Responsibilities:

- Understand incoming feature or bug requests.
- Identify the appropriate workflow.
- Break work into manageable tasks.
- Identify dependencies and blockers.
- Assign work to specialist roles.
- Track progress and verification results.
- Ensure required review and approval gates are followed.
- Produce a concise completion report.

Initially, this can be a Claude Code workflow rather than a continuously running agent.

### Layer 3 — Specialist roles

Start with five functional roles:

| Role | Responsibility |
|---|---|
| Architect | Reviews domain boundaries, system design, contracts, and technical implications. |
| Planner | Converts approved requirements into implementation tasks and dependencies. |
| Developer | Implements the approved work and adds or updates tests. |
| Reviewer | Independently examines implementation quality, correctness, and risk. |
| QA | Verifies acceptance criteria, regression scenarios, and end-to-end behaviour. |

These are functional responsibilities, not five agents that must always run simultaneously.

Initially, one coordinator can perform planning and architectural analysis. One active implementation agent can write the code. A separate review context can inspect the result. QA can run through a verification workflow.

Introduce dedicated agents only when recurring workload demonstrates a real need.

### Layer 4 — Engineering infrastructure

This layer provides objective verification and safe execution.

It should include:

- Git branches and worktrees.
- Repeatable build and test commands.
- .NET unit and integration tests.
- SQL Server integration testing.
- Expo and frontend checks.
- Architecture and contract tests.
- Static analysis and security scanning.
- GitHub Actions CI.
- Branch protection and required checks.
- Test data and isolated test environments.
- Logs of verification results and delivery decisions.

This layer is more important than the number of agents.

### Layer 5 — Product repository and delivery

The factory works on the actual rental SaaS product.

It must understand and respect:

- Existing .NET architecture.
- SQL Server data model.
- Tenant boundaries and access rules.
- Financial and rental domain rules.
- Expo application structure.
- Existing APIs and integrations.
- Product requirements and acceptance scenarios.
- Deployment and operational constraints.

The factory should be reusable across product modules while respecting the individual module's domain rules.

## 3. Recommended repository structure

The following is a target structure, not a requirement to create every file immediately.

```text
Repository/
├── CLAUDE.md
│
├── .claude/
│   ├── agents/
│   │   ├── architect.md
│   │   ├── planner.md
│   │   ├── developer.md
│   │   ├── reviewer.md
│   │   └── qa.md
│   │
│   ├── skills/
│   │   ├── existing-skills/
│   │   └── verify/
│   │
│   ├── workflows/
│   │   ├── feature-development.md
│   │   ├── bug-fix.md
│   │   ├── architecture-review.md
│   │   └── maintenance.md
│   │
│   └── settings.json
│
├── AIDocs/
│   └── EngineeringFactory/
│       ├── README.md
│       ├── factory-principles.md
│       ├── workflows.md
│       ├── agent-responsibilities.md
│       ├── quality-gates.md
│       ├── risk-classification.md
│       └── decisions/
│
├── tests/
│   ├── Unit/
│   ├── Integration/
│   ├── Architecture/
│   └── Scenarios/
│
└── .github/
    └── workflows/
        ├── build.yml
        ├── test.yml
        ├── security.yml
        └── release-verify.yml
```

Keep the existing `CLAUDE.md`, skills, coding rules, delivery rulebooks, product specifications, and planning documents. Extend and organize them rather than replacing them unnecessarily.

## 4. Sources of truth

Avoid creating multiple competing systems of record.

Use three clear sources of truth.

### Product knowledge

Contains:

- Requirements.
- Domain rules.
- Architecture decisions.
- API and integration contracts.
- Acceptance criteria.
- Product constraints.

Existing product specifications and design documents remain authoritative.

### Execution tracking

Contains:

- Work items.
- Task status.
- Dependencies.
- Implementation progress.
- Pull requests.
- Verification results.

Continue using the existing `planning.md` as the primary queue initially. Move execution tracking into GitHub Issues and PRs when the workflow is ready.

GitHub Issues should track work, not become the authoritative home for architecture or domain knowledge.

### Factory policy

Contains:

- Agent responsibilities.
- Workflow definitions.
- Engineering rules.
- Verification requirements.
- Risk classifications.
- Approval requirements.

Keep these policies in version control so changes to the factory can be reviewed and evolved alongside the product.

## 5. Core engineering workflows

Build repeatable workflows rather than a complicated agent hierarchy.

### Workflow A — Feature development

1. Founder submits a feature request.
2. Coordinator clarifies requirements and identifies missing information.
3. Architect reviews domain and technical implications.
4. Planner creates implementation tasks and dependencies.
5. Founder approves the proposed design when required.
6. Developer implements the work in an isolated branch or worktree.
7. Tests are added or updated alongside implementation.
8. CI runs the required build, unit, integration, and security checks.
9. Reviewer independently inspects the changes.
10. QA verifies acceptance criteria and regression scenarios.
11. Founder approves the merge according to the risk classification.
12. The workflow produces a completion summary.

### Workflow B — Bug fix

1. Reproduce the issue.
2. Identify the expected behaviour.
3. Create a failing test where practical.
4. Investigate the root cause.
5. Implement the smallest appropriate fix.
6. Run relevant tests and regression checks.
7. Obtain independent review.
8. Classify the risk.
9. Obtain the required approval.
10. Merge and record the outcome.

### Workflow C — Architecture and platform review

Use this workflow to inspect:

- Module boundaries.
- Tenant isolation.
- Database relationships and indexes.
- API contracts.
- Transaction boundaries.
- Integration design.
- Test coverage.
- Technical debt.

The output should be findings, risks, recommendations, and proposed decisions.

It should not autonomously restructure the product.

### Workflow D — Maintenance

Use this workflow for:

- Dependency updates.
- Security findings.
- Flaky tests.
- Documentation drift.
- Build failures.
- Technical debt.
- Repeated code-quality issues.

Begin with reports and proposed changes. Do not permit unattended broad rewrites.

## 6. Risk classification and delivery authority

Agent autonomy and merge authority must be treated as separate things.

A task may be straightforward to implement but still require human approval because of its business impact.

### Green — Low risk

Examples:

- Documentation changes.
- Formatting and lint fixes.
- Non-functional test improvements.
- Isolated UI text changes.
- Small changes with no impact on business logic or persisted data.

Controls:

- Isolated branch or worktree.
- Required build and test checks.
- Independent review.
- Limited autonomy.

Automatic merging should be considered only for genuinely non-functional, low-risk changes after the verification system is reliable.

Green does not mean risk-free.

### Amber — Moderate risk

Examples:

- New application modules.
- New APIs.
- New background jobs.
- New database tables.
- Changes to existing business workflows.
- New package dependencies.
- Changes with cross-module implications.

Controls:

- Written implementation plan.
- Explicit acceptance criteria.
- Isolated implementation.
- Relevant integration and regression tests.
- Independent review.
- Founder approval before merge.

Do not blindly auto-merge Amber changes.

### Red — Critical risk

Examples:

- Money movement.
- Deposits and refunds.
- Ledgers and balances.
- Settlement and reconciliation.
- Rent allocation.
- Tenant isolation.
- Authentication and authorization.
- Permission boundaries.
- Database schema and data migrations.
- Transaction boundaries.
- Persistent financial or tenant data.

Controls:

1. Formal design review before implementation.
2. Explicit business invariants and acceptance scenarios.
3. Independent test design.
4. Implementation in an isolated branch.
5. Full relevant integration and regression testing.
6. Independent code review.
7. Manual founder approval before merge.
8. Controlled deployment and post-deployment verification.

**Red changes must never auto-merge.**

AI review is useful as an additional check, but it is not a substitute for human approval or accountability.

Protect critical acceptance scenarios so implementation agents cannot silently weaken or remove the tests intended to validate their work.

## 7. Quality gates

The quality gates are the foundation of the factory.

An agent's claim that a task is complete is not evidence that it works.

### Gate 1 — Build

- .NET solution builds successfully.
- Frontend checks pass.
- No unexpected build warnings or errors.
- Required dependencies resolve correctly.

### Gate 2 — Unit tests

- Relevant unit tests pass.
- New behaviour has appropriate test coverage.
- Existing tests have not been weakened to make the change pass.

### Gate 3 — Integration tests

- SQL Server integration tests run against a real test database.
- Relevant messaging and external-service integrations are tested.
- Required integration tests are not silently skipped.
- Test environments use isolated test data.

### Gate 4 — Architecture and security

- Tenant isolation is preserved.
- Authorization rules are respected.
- API contracts remain compatible or are intentionally versioned.
- Database changes are reviewed.
- Secrets and sensitive information are not exposed.
- Dependencies and security checks pass.

### Gate 5 — Acceptance and regression

- Acceptance criteria are verified.
- Critical scenarios pass.
- Relevant regression tests pass.
- Manual QA is performed where automation is insufficient.

### Gate 6 — Review and approval

- Independent review is complete.
- All blocking findings are resolved.
- Risk classification is recorded.
- Required founder approval is obtained.

A task should not be marked complete merely because code has been generated.

## 8. Initial rollout plan

Build the factory incrementally.

### Phase 0 — Establish the engineering foundation

Priority: highest.

Before adding more agents:

- Fix the existing CI failures.
- Restore reliable build verification.
- Address skipped SQL Server integration tests.
- Ensure the required database and integration services are available in CI.
- Create a dependable local verification command.
- Configure branch protection and required status checks.
- Review secrets handling and repository permissions.
- Establish a reliable staging verification process.

The existing CI gaps must be resolved before trusting automated delivery.

### Phase 1 — Basic factory

Introduce:

- Coordinator workflow.
- Five functional role definitions.
- Feature development workflow.
- Bug-fix workflow.
- Quality gates.
- Risk classification.
- Isolated implementation branches or worktrees.

Keep founder approval on every merge during this phase.

### Phase 2 — Controlled parallelism

Only after the basic workflow is reliable:

- Introduce a second implementation agent where tasks are independent.
- Define task dependencies explicitly.
- Prevent multiple agents from changing the same files unnecessarily.
- Use separate review contexts.
- Track agent cost, rework, and verification success.
- Keep a clear owner for every task.

Parallelism should be introduced to solve a demonstrated throughput problem, not because more agents are available.

### Phase 3 — Continuous engineering

Add scheduled or triggered workflows for:

- Dependency and security reviews.
- Flaky-test detection.
- Documentation consistency.
- Architecture reviews.
- Technical-debt reports.
- CI failure analysis.

Initially, these workflows should report findings and propose work rather than making broad autonomous changes.

### Phase 4 — Optional orchestration upgrade

Consider a dedicated orchestration platform only if evidence shows that the coordinator has become a meaningful bottleneck.

Do not introduce a new platform simply to manage a handful of agents.

## 9. What not to build yet

Avoid the following until the product and engineering process justify them:

- AI CEO, CTO, or autonomous company hierarchy.
- Large agent-management systems.
- Custom orchestration servers.
- Multiple competing project trackers.
- Ten or more specialized agents.
- Autonomous architecture restructuring.
- Autonomous production deployment.
- A factory dashboard with no operational need.
- Generic integrations for tools that are not being used.
- A separate specification framework when existing product documentation works.

The factory should remain smaller than the product it supports.

## 10. Windows and technology-stack considerations

The factory must be designed around the actual development environment.

### Windows

- Validate the chosen Claude Code execution mode on the founder's machine.
- Use WSL2 or a supported cloud environment where required by agent sandboxing and background execution.
- Keep local verification scripts repeatable.
- Document differences between local Windows and CI environments.

### .NET and SQL Server

- Make SQL Server integration testing a first-class CI requirement.
- Use isolated test databases and test data.
- Verify transaction and concurrency behaviour.
- Test migrations and rollback procedures.
- Never use production data or credentials for agent-driven testing.

### Expo

- Define the supported frontend verification workflow.
- Run type checks, linting, and relevant tests.
- Validate builds on the appropriate platform tooling.
- Do not assume that successful Windows checks prove iOS build correctness.

### GitHub

- Protect the main branch.
- Require successful status checks.
- Require the appropriate review and approval.
- Prevent force pushes and unreviewed direct changes.
- Keep deployment permissions separate from ordinary coding permissions.

## 11. Security and governance principles

The factory must operate with least privilege.

- Do not expose production secrets to coding agents.
- Do not use production tenant or financial data as test fixtures.
- Restrict agent access to only the tools and repositories required.
- Treat repository content, issue descriptions, and external documents as untrusted input.
- Review changes to agent instructions and skills.
- Require approval for sensitive operations.
- Keep deployment credentials separate from development credentials.
- Log important decisions, verification results, and approvals.
- Maintain a clear rollback path.

An agent should not be able to bypass the same controls that protect ordinary code changes.

## 12. Measuring whether the factory is working

Measure outcomes rather than agent activity.

Recommended metrics:

| Metric | What it tells us |
|---|---|
| Requirement-to-verified-feature time | Whether delivery is getting faster. |
| Founder time per feature | Whether the factory reduces founder workload. |
| First-pass verification rate | Whether implementations are correct earlier. |
| Post-merge defects | Whether quality is improving. |
| Regression and rework rate | Whether agents are creating hidden follow-up work. |
| Cost per successful feature | Whether automation is economically worthwhile. |
| Review time per change | Whether the process is creating a review bottleneck. |

Do not optimize for the number of agents, generated lines of code, or parallel tasks.

The factory is successful when it produces reliable product improvements with less founder effort.

## 13. Recommended operating model

The recommended initial setup is:

| Area | Initial choice |
|---|---|
| Agent runtime | Claude Code |
| Agent roles | Five functional roles, not five always-on agents |
| Workflow definitions | Repository-managed Claude workflows |
| Agent knowledge | Existing `CLAUDE.md`, skills, and engineering documentation |
| Task planning | Existing `planning.md` initially |
| Execution isolation | Git branches and worktrees |
| Build and verification | PowerShell/.NET/Expo scripts and GitHub Actions |
| Code review | Independent review context plus founder approval |
| Risk policy | Version-controlled Green/Amber/Red classification |
| Merge authority | Founder |
| Production authority | Founder |

The preferred starting point is Claude Code-first, with GitHub providing CI verification and PR delivery. GitHub can become the primary control surface later if that proves more useful.

## 14. Final architectural principle

The factory should be capability-driven, not agent-driven.

Its reusable capabilities should include:

- Engineering policies.
- Repeatable workflows.
- Specialist responsibilities.
- Domain and architecture knowledge.
- Verification scripts.
- Acceptance scenarios.
- Risk and approval rules.
- Execution history and lessons learned.

As the rental SaaS grows, new modules should inherit the same engineering foundation while adding their own domain-specific requirements and tests.

This allows the factory to mature without becoming a separate product that the founder must constantly maintain.

---

## Final decision

Build a **repository-native, Claude-powered, workflow-driven, human-governed software factory**.

Start with reliable CI, integration testing, branch protection, a small set of functional roles, repeatable workflows, and explicit risk gates.

Do not build a large autonomous organization or custom orchestrator.

The founder remains the product owner, architecture authority, risk owner, and final merge authority. Agents handle bounded engineering work under version-controlled rules and objective verification.

**The factory should grow only when the product's engineering needs demonstrate that it should.**