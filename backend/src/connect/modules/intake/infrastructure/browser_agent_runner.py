"""Runs a client's browser agent in the browser worker (`integrations/browser`).

An agent's three lists of steps become the worker's scripts: `sign_in` once (steps marked
`when_code` only when the login has a sign-in code secret), then for each set of inputs the
task, then the row steps once per result row (`{row.index}` from 1, at most `MAX_ROWS`).
Everything runs in one fresh browser and context, so no cookies are shared between
clients or runs, and only the agent's allowed hosts are ever opened.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

import structlog

from connect.integrations.browser.runner import (
    BrowserOptions,
    BrowserRunner,
    BrowserSession,
    Launcher,
    RunResult,
    host_of,
    launch_installed_chrome,
)
from connect.integrations.browser.script import Inputs, PageMap, Script, ScriptError, Step
from connect.integrations.dme.logins import PortalLogin
from connect.integrations.ports import OutsideSystemError
from connect.modules.intake.application.browser_agents import AgentResult, TaskResult
from connect.modules.intake.domain.browser_agents import (
    MAX_ROWS,
    ROW_COUNT,
    ROW_INDEX,
    TARGET_LABEL,
    AgentStep,
    AgentVersion,
)

_log = structlog.get_logger()


def to_script(name: str, steps: Sequence[AgentStep], *, pictures: bool) -> Script:
    """The worker's script for one list of steps. With `pictures`, a screenshot follows
    every step (for the studio's test run)."""
    out: list[Step] = []
    for step in steps:
        out.append(
            Step(
                kind=step.kind,
                name=step.key,
                target=step.target,
                value=step.value,
                into=step.into,
                read=step.read,
                attribute=step.attribute,
                optional=step.optional,
                writes=step.writes,
                denies_login=step.denies_login,
                timeout_s=step.timeout_s,
            )
        )
        if pictures and step.kind != "screenshot":
            out.append(Step("screenshot", f"{step.key} (after)"))
    return Script(name, tuple(out))


class _Failed(Exception):
    def __init__(self, result: RunResult) -> None:
        super().__init__(result.problem)
        self.result = result


class BrowserAgentRunner:
    """`AgentRunner` with Playwright and the installed Chrome."""

    def __init__(
        self,
        *,
        step_timeout_s: float = 20.0,
        total_timeout_s: float = 180.0,
        headless: bool = True,
        optional_timeout_s: float | None = None,
        launcher: Launcher = launch_installed_chrome,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._step_s = step_timeout_s
        self._total_s = total_timeout_s
        self._headless = headless
        self._optional_s = optional_timeout_s
        self._launcher = launcher
        self._clock = clock

    def run(
        self,
        agent: AgentVersion,
        *,
        base_url: str,
        login: PortalLogin,
        tasks: Sequence[Mapping[str, str]],
        picture_each_step: bool = False,
    ) -> AgentResult:
        options = BrowserOptions(
            base_url=base_url,
            allowed_hosts=frozenset(agent.allowed_hosts),
            step_timeout_s=self._step_s,
            total_timeout_s=self._total_s,
            headless=self._headless,
            system=TARGET_LABEL[agent.system],
            optional_timeout_s=self._optional_s,
        )
        if host_of(base_url) not in options.allowed_hosts:
            return AgentResult("failed", "failed", problem="The address is not an allowed host.")
        try:
            runner = (
                BrowserRunner(options, PageMap(dict(agent.page_map)), launcher=self._launcher)
                if self._clock is None
                else BrowserRunner(
                    options,
                    PageMap(dict(agent.page_map)),
                    launcher=self._launcher,
                    clock=self._clock,
                )
            )
        except ScriptError as error:
            return AgentResult("failed", "failed", problem=str(error))
        sign_in = to_script(
            "sign_in",
            [s for s in agent.sign_in if login.totp_secret or not s.when_code],
            pictures=picture_each_step,
        )
        task = to_script("task", agent.steps, pictures=picture_each_step)
        row = to_script("row", agent.row_steps, pictures=picture_each_step)
        secrets = {
            "login.username": login.username,
            "login.password": login.password,
            "login.totp_secret": login.totp_secret,
        }
        done: list[str] = []
        results: list[TaskResult] = []
        _log.info("browser_agent.start", version=agent.version, tasks=len(tasks))
        try:
            with runner.session() as session:
                try:
                    if sign_in.steps:
                        self._go(session, sign_in, Inputs(secrets), done)
                    for values in tasks:
                        results.append(self._task(session, agent, task, row, values, done))
                except _Failed as failed:
                    found = failed.result
                    return AgentResult(
                        "failed",
                        found.failure or "failed",
                        failed_step=found.failed_step.removesuffix(" (after)"),
                        failed_key=found.failed_key,
                        problem=found.problem,
                        tasks=tuple(results),
                        screenshots=tuple((s.name, s.data) for s in session.screenshots),
                        steps_done=tuple(done),
                    )
                except ScriptError as error:
                    return AgentResult(
                        "failed",
                        "failed",
                        problem=f"The agent does not fit together: {error}",
                        tasks=tuple(results),
                        screenshots=tuple((s.name, s.data) for s in session.screenshots),
                        steps_done=tuple(done),
                    )
                return AgentResult(
                    "done",
                    tasks=tuple(results),
                    screenshots=tuple((s.name, s.data) for s in session.screenshots),
                    steps_done=tuple(done),
                )
        except OutsideSystemError as error:
            # The browser could not start: nothing was opened.
            return AgentResult("failed", "failed", problem=str(error), steps_done=tuple(done))

    def _go(
        self, session: BrowserSession, script: Script, inputs: Inputs, done: list[str]
    ) -> RunResult:
        result = session.run(script, inputs)
        for step in script.steps:
            if result.outcome != "done" and step.name == result.failed_step:
                break
            if step.kind != "screenshot" or not step.name.endswith(" (after)"):
                done.append(f"{script.name}: {step.name}")
        if result.outcome != "done":
            raise _Failed(result)
        return result

    def _task(
        self,
        session: BrowserSession,
        agent: AgentVersion,
        task: Script,
        row: Script,
        values: Mapping[str, str],
        done: list[str],
    ) -> TaskResult:
        read = self._go(session, task, Inputs(dict(values)), done).variables
        out = {k: v for k, v in read.items() if k != ROW_COUNT}
        if not agent.row_steps:
            return TaskResult(values=out)
        text = read.get(ROW_COUNT, "").strip() or "0"
        try:
            count = max(0, int(text))
        except ValueError:
            raise _Failed(
                RunResult(
                    script="task",
                    outcome="failed",
                    failed_step="read row count",
                    problem=(
                        f"{TARGET_LABEL[agent.system]}: the number of result rows could not "
                        "be read."
                    ),
                    failure="unknown" if session.wrote else "failed",
                )
            ) from None
        rows: list[dict[str, str]] = []
        for index in range(1, min(count, MAX_ROWS) + 1):
            got = self._go(
                session, row, Inputs({**values, **read, ROW_INDEX: str(index)}), done
            ).variables
            rows.append(dict(got))
        return TaskResult(values=out, rows=tuple(rows), rows_left_out=max(0, count - MAX_ROWS))
