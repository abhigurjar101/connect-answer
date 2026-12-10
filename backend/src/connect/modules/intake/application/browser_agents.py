"""Browser agents: the studio (versions, proposals, test runs), run history and retention.

The model proposes, code decides: a proposal of steps from a plain-English description is
read step by step with the same checks as a person's edit, shown as a difference, and
saved only when a person accepts it (by saving the draft). Nothing here runs a draft from
an order: only `runnable` versions run there (see `browser_sns.py`).

A run keeps safe words only (the browser worker's messages name the step and key, never
the page), the screenshots in the client's file store, and the outputs sealed apart.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, cast, runtime_checkable
from uuid import UUID, uuid4

import structlog

from connect.integrations.dme.logins import PortalLogin
from connect.integrations.ports import LanguageModel, LlmError, LlmMessage, LlmTextDelta
from connect.modules.intake.domain.browser_agents import (
    MAX_STEPS,
    SECTION_LABEL,
    TEMPLATE_BY_KEY,
    AgentRun,
    AgentStep,
    AgentVersion,
    RunOutcome,
    RunOutputs,
    RunSettings,
    Section,
    StepChange,
    Trigger,
    approval_problems,
    approve,
    clean_retention,
    draft_of,
    new_agent,
    runnable,
    save_draft,
    step_diff,
    step_json,
    step_of,
    switch,
    url_allowed,
)
from connect.modules.intake.domain.browser_agents import retire as retire_version
from connect.modules.intake.domain.connections import site_or_none, switched_off
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

_log = structlog.get_logger()

FailureKind = Literal["", "not_connected", "unknown", "failed"]


# ---- ports --------------------------------------------------------------------------


class BrowserAgentStore(Protocol):
    async def agent_versions(
        self, tenant_id: UUID, agent_id: UUID | None = None
    ) -> list[AgentVersion]:
        """Every version of one agent, or of every agent, oldest first."""
        ...

    async def save_agent_version(self, version: AgentVersion) -> None: ...

    async def add_agent_run(self, run: AgentRun, outputs: RunOutputs) -> None: ...

    async def agent_runs(self, tenant_id: UUID, agent_id: UUID, *, limit: int) -> list[AgentRun]:
        """Newest first."""
        ...

    async def last_agent_runs(self, tenant_id: UUID) -> dict[UUID, AgentRun]:
        """Each agent's newest run."""
        ...

    async def agent_run(self, tenant_id: UUID, run_id: UUID) -> AgentRun | None: ...

    async def agent_run_outputs(self, tenant_id: UUID, run_id: UUID) -> RunOutputs | None: ...

    async def run_settings(self, tenant_id: UUID) -> RunSettings: ...

    async def save_run_settings(self, tenant_id: UUID, settings: RunSettings, by: UUID) -> None: ...

    async def drop_runs_before(self, tenant_id: UUID, before: datetime) -> tuple[int, list[str]]:
        """Delete the runs started before `before`; return how many, and their screenshots'
        file keys."""
        ...


class PortalLogins(Protocol):
    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None: ...


class SiteGate(Protocol):
    """Whether the client switched a website on (Connections → Logins). A website that is
    not one of the switched ones (a payer portal, another website) is always on."""

    async def site_on(self, tenant_id: UUID, system: str) -> bool: ...

    async def permission_confirmed(self, tenant_id: UUID, system: str) -> bool:
        """Whether the client confirmed the website's written permission for robots."""
        ...


class RunFiles(Protocol):
    async def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    async def get(self, *, key: str) -> bytes: ...


@runtime_checkable
class DeletesFiles(Protocol):
    async def delete(self, *, key: str) -> None: ...


@dataclass(frozen=True, slots=True)
class TaskResult:
    """What one pass of the task (and its rows) read."""

    values: Mapping[str, str] = field(default_factory=dict[str, str])
    rows: tuple[Mapping[str, str], ...] = ()
    rows_left_out: int = 0


@dataclass(frozen=True, slots=True)
class AgentResult:
    """What a run did. `tasks` may hold patient data: never log it."""

    outcome: Literal["done", "failed"]
    failure: FailureKind = ""
    failed_step: str = ""
    failed_key: str = ""
    problem: str = ""
    tasks: tuple[TaskResult, ...] = ()
    screenshots: tuple[tuple[str, bytes], ...] = field(default=(), repr=False)
    steps_done: tuple[str, ...] = ()


class AgentRunner(Protocol):
    """Runs an agent in the browser worker. Blocking: called on a worker thread."""

    def run(
        self,
        agent: AgentVersion,
        *,
        base_url: str,
        login: PortalLogin,
        tasks: Sequence[Mapping[str, str]],
        picture_each_step: bool = False,
    ) -> AgentResult:
        """Sign in once, then run the task (and its rows) once for each mapping of inputs."""
        ...


# ---- views --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AgentSummary:
    agent_id: UUID
    name: str
    system: str
    purpose: str
    active_version: int | None
    """The approved version, if any."""
    newest: AgentVersion
    enabled: bool
    writes_data: bool
    versions: int
    has_draft: bool
    has_login: bool
    last_run: AgentRun | None
    site_on: bool = True
    """False: the client switched the website off (Connections → Logins)."""


@dataclass(frozen=True, slots=True)
class Proposal:
    section: Section
    steps: tuple[AgentStep, ...]
    changes: tuple[StepChange, ...]
    problems: tuple[str, ...]
    """Steps the model proposed that code refused, and why. They are left out."""


@dataclass(frozen=True, slots=True)
class TestRun:
    run: AgentRun
    outputs: RunOutputs


# ---- the model's proposal -----------------------------------------------------------

_PROPOSE = """You help a person write the steps of a browser agent: a script that drives a
website for a medical equipment supplier. You do not see the website. You are given what
the person wants in plain English, the page map (keys that name things on the screens,
with their CSS selectors), the agent's inputs, and the current steps.

Propose the full list of steps for the section named. Rules:
- Use only these kinds: goto, fill, click, select, wait_for, read, assert_text,
  screenshot, totp.
- Each step has a short key in lower case plain words, unique in the section.
- A step acts on a page map key given in "target". Use only keys from the page map.
- Values put in inputs as {input.name}. Use only the inputs listed, outputs read earlier,
  {row.index} in row steps, and {login.username}, {login.password},
  {login.totp_secret} only in sign-in steps.
- A read step names the output in "into". Mark "writes": true on a click that saves.
- Never put patient data in a key.

Answer with one JSON object and nothing else:
{"steps": [{"kind": "...", "key": "...", "target": "...", "value": "...", "into": "...",
"writes": false}]}"""


def _proposal_prompt(agent: AgentVersion, section: Section, description: str) -> str:
    return json.dumps(
        {
            "section": SECTION_LABEL[section],
            "wanted": description,
            "page_map": dict(agent.page_map),
            "inputs": list(agent.inputs),
            "current_steps": [step_json(s) for s in agent.section(section)],
        }
    )


def _json_object(text: str) -> Mapping[str, object] | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        found = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return cast(Mapping[str, object], found) if isinstance(found, dict) else None


def ask_model(model: LanguageModel, agent: AgentVersion, section: Section, wanted: str) -> str:
    """The model's answer, as text. Blocking."""
    said: list[str] = []
    try:
        conversation = model.start(
            system=_PROPOSE,
            tools=[],
            messages=[LlmMessage("user", _proposal_prompt(agent, section, wanted))],
        )
        for item in conversation.stream_turn():
            if isinstance(item, LlmTextDelta):
                said.append(item.text)
    except LlmError as error:
        raise ValidationError(f"The model could not propose steps ({error}).") from error
    return "".join(said)


def read_proposal(agent: AgentVersion, section: Section, answer: str) -> Proposal:
    """Code decides: each proposed step is read like a person's edit and checked against
    the page map. A step that does not fit is left out and named in `problems`."""
    found = _json_object(answer)
    raw = found.get("steps") if found is not None else None
    if not isinstance(raw, list):
        raise ValidationError("The model did not propose any steps. Try other words.")
    steps: list[AgentStep] = []
    problems: list[str] = []
    for item in cast(list[object], raw)[:MAX_STEPS]:
        try:
            step = step_of(item)
        except ValidationError as error:
            problems.append(str(error))
            continue
        if step.target and step.target not in agent.page_map:
            problems.append(f"step '{step.key}' names '{step.target}', not in the page map")
            continue
        if any(s.key == step.key for s in steps):
            problems.append(f"step '{step.key}' was proposed twice")
            continue
        steps.append(step)
    candidate = _with_section(agent, section, tuple(steps))
    for problem in approval_problems(candidate)[:1]:
        if not candidate.placeholder or "placeholder" not in problem:
            problems.append(f"With these steps: {problem}")
    return Proposal(
        section=section,
        steps=tuple(steps),
        changes=tuple(step_diff(agent.section(section), steps)),
        problems=tuple(problems),
    )


def _with_section(
    agent: AgentVersion, section: Section, steps: tuple[AgentStep, ...]
) -> AgentVersion:
    if section == "sign_in":
        return replace(agent, sign_in=steps)
    if section == "row_steps":
        return replace(agent, row_steps=steps)
    return replace(agent, steps=steps)


# ---- the desk -----------------------------------------------------------------------


def outcome_of(result: AgentResult) -> RunOutcome:
    if result.outcome == "done":
        return "done"
    if result.failure == "not_connected":
        return "not_connected"
    if result.failure == "unknown":
        return "unknown"
    return "failed"


class BrowserAgentDesk:
    """One client's browser agents."""

    def __init__(
        self,
        store: BrowserAgentStore,
        *,
        logins: PortalLogins | None,
        runner: AgentRunner | None,
        files: RunFiles | None,
        model: LanguageModel | None = None,
        sites: SiteGate | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._logins = logins
        self._runner = runner
        self._files = files
        self._model = model
        self._sites = sites
        self._now = now
        self._clock = clock

    @property
    def proposes(self) -> bool:
        return self._model is not None

    # ---- looking ---------------------------------------------------------------------

    async def list(self, tenant_id: UUID) -> list[AgentSummary]:
        versions = await self._store.agent_versions(tenant_id)
        last = await self._store.last_agent_runs(tenant_id)
        by_agent: dict[UUID, list[AgentVersion]] = {}
        for version in versions:
            by_agent.setdefault(version.agent_id, []).append(version)
        found: list[AgentSummary] = []
        for agent_id, group in by_agent.items():
            newest = max(group, key=lambda v: v.version)
            active = next((v for v in group if v.status == "approved"), None)
            shown = active or newest
            found.append(
                AgentSummary(
                    agent_id=agent_id,
                    name=shown.name,
                    system=shown.system,
                    purpose=shown.purpose,
                    active_version=active.version if active is not None else None,
                    newest=newest,
                    enabled=active is not None and active.enabled,
                    writes_data=shown.writes_data,
                    versions=len(group),
                    has_draft=any(v.status == "draft" for v in group),
                    has_login=self.has_login(tenant_id, shown.login_portal),
                    last_run=last.get(agent_id),
                    site_on=await self.site_on(tenant_id, shown.system),
                )
            )
        return sorted(found, key=lambda s: s.name.casefold())

    def has_login(self, tenant_id: UUID, portal: str) -> bool:
        if self._logins is None:
            return False
        try:
            login = self._logins.login(tenant_id, portal)
        except ValueError:
            return False
        return login is not None and login.complete

    async def site_on(self, tenant_id: UUID, system: str) -> bool:
        """Whether the client switched the website on. Without the switches (a test of
        this desk alone): on."""
        return True if self._sites is None else await self._sites.site_on(tenant_id, system)

    async def permission_confirmed(self, tenant_id: UUID, system: str) -> bool:
        """Whether the client confirmed the website's written permission for robots
        (Connections, Logins). Without the switches: not confirmed."""
        if self._sites is None:
            return False
        return await self._sites.permission_confirmed(tenant_id, system)

    @property
    def runs_agents(self) -> bool:
        """Whether the browser worker is set up on this server."""
        return self._runner is not None

    async def sign_in_agent(self, tenant_id: UUID, system: str) -> AgentVersion | None:
        """The approved agent for the website whose sign-in steps a sign-in test runs: a
        switched-on one first. None: no approved agent with sign-in steps."""
        versions = await self._store.agent_versions(tenant_id)
        found = [v for v in versions if v.status == "approved" and v.system == system and v.sign_in]
        found.sort(key=lambda v: (not v.enabled, v.name.casefold()))
        return found[0] if found else None

    async def versions(self, tenant_id: UUID, agent_id: UUID) -> list[AgentVersion]:
        found = await self._store.agent_versions(tenant_id, agent_id)
        if not found:
            raise NotFoundError("no such browser agent")
        return sorted(found, key=lambda v: v.version, reverse=True)

    async def version(self, tenant_id: UUID, version_id: UUID) -> AgentVersion:
        found = next(
            (v for v in await self._store.agent_versions(tenant_id) if v.id == version_id), None
        )
        if found is None:
            raise NotFoundError("no such version")
        return found

    async def approved(self, tenant_id: UUID) -> list[AgentVersion]:
        """The approved version of each agent, for the process editor's block."""
        versions = await self._store.agent_versions(tenant_id)
        return sorted(
            (v for v in versions if v.status == "approved"), key=lambda v: v.name.casefold()
        )

    async def runnable_for(self, tenant_id: UUID, purpose: str, system: str) -> AgentVersion | None:
        """The approved, switched-on agent for this purpose and website, if there is one."""
        versions = await self._store.agent_versions(tenant_id)
        by_agent: dict[UUID, list[AgentVersion]] = {}
        for version in versions:
            by_agent.setdefault(version.agent_id, []).append(version)
        for group in by_agent.values():
            found = runnable(group)
            if found is not None and found.purpose == purpose and found.system == system:
                return found
        return None

    # ---- changing --------------------------------------------------------------------

    async def create(
        self, tenant_id: UUID, *, by: UUID, body: Mapping[str, Any] | None, template: str = ""
    ) -> AgentVersion:
        """A new agent, as version 1 (a draft): from a built-in template, or from a body."""
        if template:
            chosen = TEMPLATE_BY_KEY.get(template)
            if chosen is None:
                raise ValidationError("no such template")
            agent = new_agent(tenant_id, chosen.draft, by=by, now=self._now(), template=chosen.key)
        else:
            if body is None:
                raise ValidationError("say what the agent is")
            agent = new_agent(tenant_id, draft_of(body), by=by, now=self._now())
        await self._store.save_agent_version(agent)
        _log.info("browser_agent.created", template=template or "-")
        return agent

    async def save(
        self, tenant_id: UUID, agent_id: UUID, body: Mapping[str, Any], *, by: UUID
    ) -> AgentVersion:
        versions = await self.versions(tenant_id, agent_id)
        changed = save_draft(versions, draft_of(body), by=by, now=self._now())
        await self._store.save_agent_version(changed)
        return changed

    async def approve(
        self, tenant_id: UUID, version_id: UUID, *, by: UUID, administrator: bool
    ) -> AgentVersion:
        target = await self.version(tenant_id, version_id)
        versions = await self.versions(tenant_id, target.agent_id)
        changed = approve(versions, version_id, by=by, administrator=administrator, now=self._now())
        for version in changed:
            await self._store.save_agent_version(version)
        _log.info("browser_agent.approved", version=changed[-1].version)
        return changed[-1]

    async def retire(
        self, tenant_id: UUID, version_id: UUID, *, administrator: bool
    ) -> AgentVersion:
        target = await self.version(tenant_id, version_id)
        changed = retire_version(target, administrator=administrator, now=self._now())
        await self._store.save_agent_version(changed)
        return changed

    async def switch(
        self, tenant_id: UUID, agent_id: UUID, on: bool, *, administrator: bool
    ) -> AgentVersion:
        versions = await self.versions(tenant_id, agent_id)
        active = next((v for v in versions if v.status == "approved"), None)
        if active is None:
            raise ConflictError("approve a version first")
        changed = switch(active, on, administrator=administrator, now=self._now())
        await self._store.save_agent_version(changed)
        return changed

    # ---- the studio's proposal -------------------------------------------------------

    async def propose(
        self, tenant_id: UUID, version_id: UUID, section: Section, description: str
    ) -> Proposal:
        """Steps the model proposes from plain English. Nothing is saved: the person
        accepts by saving the draft with them, or rejects by doing nothing."""
        if self._model is None:
            raise ValidationError("No model is connected here, so steps cannot be proposed.")
        wanted = " ".join(description.split())
        if not wanted:
            raise ValidationError("describe what the agent should do")
        if len(wanted) > 2000:
            raise ValidationError("keep the description under 2000 characters")
        agent = await self.version(tenant_id, version_id)
        answer = await asyncio.to_thread(ask_model, self._model, agent, section, wanted)
        return read_proposal(agent, section, answer)

    # ---- running ---------------------------------------------------------------------

    async def test_run(
        self,
        tenant_id: UUID,
        version_id: UUID,
        *,
        url: str,
        values: Mapping[str, str],
        by: UUID,
        confirm_writes: bool = False,
    ) -> TestRun:
        """Run a version (a draft too) once, from the address the person gives, with the
        client's stored login. A screenshot is kept after every step."""
        agent = await self.version(tenant_id, version_id)
        if agent.status == "retired":
            raise ConflictError("a retired version does not run")
        if not url_allowed(url, agent.allowed_hosts):
            raise ValidationError(
                "the address must be https on one of the agent's allowed hosts (plain http "
                "only to this machine)"
            )
        if agent.writes_data and not confirm_writes:
            raise ValidationError(
                "This agent saves data in the website. Tick the box to confirm the test run "
                "may save there."
            )
        missing = [name for name in agent.inputs if not str(values.get(name, "")).strip()]
        if missing:
            raise ValidationError(f"give a test value for: {', '.join(missing)}")
        task = {name: str(values[name]) for name in agent.inputs}
        run, outputs, _result = await self.run(
            agent,
            tenant_id,
            base_url=url,
            tasks=[task],
            trigger="test",
            user_id=by,
            picture_each_step=True,
        )
        return TestRun(run, outputs)

    async def sign_in_test(
        self, tenant_id: UUID, agent: AgentVersion, *, by: UUID
    ) -> tuple[AgentRun, AgentResult]:
        """Only the agent's sign-in steps, from its start address, with the client's login,
        then stop: no task and no row runs, so nothing is read or saved after the sign-in.
        A picture follows each step, as in a test run."""
        only = replace(agent, steps=(), row_steps=(), inputs=())
        run, _outputs, result = await self.run(
            only,
            tenant_id,
            base_url=agent.start_url,
            tasks=[],
            trigger="login_test",
            user_id=by,
            picture_each_step=True,
        )
        return run, result

    async def run(
        self,
        agent: AgentVersion,
        tenant_id: UUID,
        *,
        base_url: str,
        tasks: Sequence[Mapping[str, str]],
        trigger: Trigger,
        user_id: UUID | None = None,
        case_id: UUID | None = None,
        picture_each_step: bool = False,
    ) -> tuple[AgentRun, RunOutputs, AgentResult]:
        """Run an agent and keep the run. A missing login or worker is kept as a run that
        could not sign in, so the history shows it. A website the client switched off runs
        nothing from an order or a process block; a person's explicit test (the studio's
        test run, the sign-in test) still runs."""
        started_at = self._now()
        began = self._clock()
        off = trigger not in ("test", "login_test") and not await self.site_on(
            tenant_id, agent.system
        )
        login = (
            self._logins.login(tenant_id, agent.login_portal) if self._logins and not off else None
        )
        if off:
            site = site_or_none(agent.system)
            result = AgentResult(
                "failed",
                "not_connected",
                problem=switched_off(site) if site is not None else "The website is switched off.",
            )
        elif self._runner is None:
            result = AgentResult(
                "failed", "failed", problem="The browser worker is not set up on this server."
            )
        elif login is None or not login.complete:
            result = AgentResult(
                "failed",
                "not_connected",
                problem=f"No login is kept for {agent.system} for this client.",
            )
        else:
            result = await asyncio.to_thread(
                self._runner.run,
                agent,
                base_url=base_url,
                login=login,
                tasks=tasks,
                picture_each_step=picture_each_step,
            )
        run_id = uuid4()
        keys = await self._keep_pictures(tenant_id, agent, run_id, result.screenshots)
        run = AgentRun(
            id=run_id,
            tenant_id=tenant_id,
            agent_id=agent.agent_id,
            agent_name=agent.name,
            version=agent.version,
            trigger=trigger,
            started_at=started_at,
            duration_ms=max(0, int((self._clock() - began) * 1000)),
            outcome=outcome_of(result),
            failed_step=result.failed_step,
            failed_key=result.failed_key,
            problem=result.problem[:500],
            case_id=case_id,
            user_id=user_id,
            screenshots=keys,
            steps_done=result.steps_done[: MAX_STEPS * 3],
        )
        outputs = RunOutputs(
            values={k: v for task in result.tasks for k, v in task.values.items()},
            rows=tuple(row for task in result.tasks for row in task.rows),
        )
        await self._store.add_agent_run(run, outputs)
        _log.info(
            "browser_agent.run",
            version=agent.version,
            trigger=trigger,
            outcome=run.outcome,
            step=run.failed_step,
            key=run.failed_key,
        )
        return run, outputs, result

    async def _keep_pictures(
        self,
        tenant_id: UUID,
        agent: AgentVersion,
        run_id: UUID,
        pictures: Sequence[tuple[str, bytes]],
    ) -> tuple[str, ...]:
        if self._files is None:
            return ()
        keys: list[str] = []
        for number, (_name, data) in enumerate(pictures, 1):
            key = f"intake/{tenant_id}/browser-agents/{agent.agent_id}/runs/{run_id}/{number}.png"
            try:
                await self._files.put(key=key, data=data, content_type="image/png")
            except Exception as error:
                _log.warning("browser_agent.picture_not_kept", error=type(error).__name__)
                continue
            keys.append(key)
        return tuple(keys)

    # ---- history ---------------------------------------------------------------------

    async def runs(self, tenant_id: UUID, agent_id: UUID, *, limit: int = 50) -> list[AgentRun]:
        return await self._store.agent_runs(tenant_id, agent_id, limit=max(1, min(limit, 200)))

    async def run_outputs(
        self, tenant_id: UUID, run_id: UUID, *, administrator: bool
    ) -> RunOutputs:
        """What a run read. It may hold patient data, so only an owner or an administrator
        opens it."""
        if not administrator:
            raise PermissionDeniedError("only an owner or an administrator opens what a run read")
        found = await self._store.agent_run_outputs(tenant_id, run_id)
        if found is None:
            raise NotFoundError("no such run")
        return found

    async def screenshot(self, tenant_id: UUID, run_id: UUID, number: int) -> bytes:
        run = await self._store.agent_run(tenant_id, run_id)
        if run is None or not 1 <= number <= len(run.screenshots) or self._files is None:
            raise NotFoundError("no such screenshot")
        return await self._files.get(key=run.screenshots[number - 1])

    async def settings(self, tenant_id: UUID) -> RunSettings:
        return await self._store.run_settings(tenant_id)

    async def save_settings(
        self, tenant_id: UUID, days: object, *, by: UUID, administrator: bool
    ) -> RunSettings:
        if not administrator:
            raise PermissionDeniedError("only an owner or an administrator changes this")
        settings = clean_retention(days)
        await self._store.save_run_settings(tenant_id, settings, by)
        return settings

    async def prune(self, tenant_id: UUID) -> int:
        """Delete the runs older than the client keeps them, with their screenshots."""
        settings = await self._store.run_settings(tenant_id)
        before = self._now() - timedelta(days=settings.retention_days)
        dropped, keys = await self._store.drop_runs_before(tenant_id, before)
        if isinstance(self._files, DeletesFiles):
            for key in keys:
                try:
                    await self._files.delete(key=key)
                except Exception as error:
                    _log.warning("browser_agent.picture_not_deleted", error=type(error).__name__)
        return dropped
