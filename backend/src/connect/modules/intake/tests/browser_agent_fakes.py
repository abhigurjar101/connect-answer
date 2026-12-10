"""In-memory stand-ins for the browser agent tests: the store, the logins, the runner and the
file store. Synthetic data only."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable, Generator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from connect.integrations.dme.logins import PortalLogin
from connect.integrations.ports import LlmMessage, LlmTextDelta, LlmToolSpec, LlmTurnEnd
from connect.modules.intake.application.browser_agents import (
    AgentResult,
    BrowserAgentDesk,
    TaskResult,
)
from connect.modules.intake.domain.browser_agents import (
    AgentRun,
    AgentVersion,
    RunOutputs,
    RunSettings,
)


@dataclass
class MemoryAgents:
    versions: dict[UUID, AgentVersion] = field(default_factory=dict[UUID, AgentVersion])
    runs: list[tuple[AgentRun, RunOutputs]] = field(
        default_factory=list[tuple[AgentRun, RunOutputs]]
    )
    settings: RunSettings = field(default_factory=RunSettings)

    async def agent_versions(
        self, tenant_id: UUID, agent_id: UUID | None = None
    ) -> list[AgentVersion]:
        found = [
            v
            for v in self.versions.values()
            if v.tenant_id == tenant_id and (agent_id is None or v.agent_id == agent_id)
        ]
        return sorted(found, key=lambda v: (str(v.agent_id), v.version))

    async def save_agent_version(self, version: AgentVersion) -> None:
        self.versions[version.id] = version
        approved = [
            v
            for v in self.versions.values()
            if v.agent_id == version.agent_id and v.status == "approved"
        ]
        assert len(approved) <= 1, "two approved versions of one agent"

    async def add_agent_run(self, run: AgentRun, outputs: RunOutputs) -> None:
        self.runs.append((run, outputs))

    async def agent_runs(self, tenant_id: UUID, agent_id: UUID, *, limit: int) -> list[AgentRun]:
        found = [r for r, _ in self.runs if r.tenant_id == tenant_id and r.agent_id == agent_id]
        return sorted(found, key=lambda r: r.started_at, reverse=True)[:limit]

    async def last_agent_runs(self, tenant_id: UUID) -> dict[UUID, AgentRun]:
        found: dict[UUID, AgentRun] = {}
        for run, _ in sorted(self.runs, key=lambda pair: pair[0].started_at):
            if run.tenant_id == tenant_id:
                found[run.agent_id] = run
        return found

    async def agent_run(self, tenant_id: UUID, run_id: UUID) -> AgentRun | None:
        return next((r for r, _ in self.runs if r.id == run_id and r.tenant_id == tenant_id), None)

    async def agent_run_outputs(self, tenant_id: UUID, run_id: UUID) -> RunOutputs | None:
        return next((o for r, o in self.runs if r.id == run_id and r.tenant_id == tenant_id), None)

    async def run_settings(self, tenant_id: UUID) -> RunSettings:
        return self.settings

    async def save_run_settings(self, tenant_id: UUID, settings: RunSettings, by: UUID) -> None:
        self.settings = settings

    async def drop_runs_before(self, tenant_id: UUID, before: datetime) -> tuple[int, list[str]]:
        old = [(r, o) for r, o in self.runs if r.tenant_id == tenant_id and r.started_at < before]
        self.runs = [pair for pair in self.runs if pair not in old]
        return len(old), [key for r, _ in old for key in r.screenshots]


@dataclass
class MemoryLogins:
    logins: dict[tuple[UUID, str], PortalLogin] = field(
        default_factory=dict[tuple[UUID, str], PortalLogin]
    )

    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None:
        return self.logins.get((tenant_id, portal))


@dataclass
class MemoryFiles:
    files: dict[str, bytes] = field(default_factory=dict[str, bytes])

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.files[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.files[key]

    async def delete(self, *, key: str) -> None:
        self.files.pop(key, None)


@dataclass
class StubRunner:
    """Answers with a fixed result and remembers what it was asked."""

    result: AgentResult = field(default_factory=lambda: AgentResult("done", tasks=(TaskResult(),)))
    asked: list[tuple[AgentVersion, str, list[dict[str, str]]]] = field(
        default_factory=list[tuple[AgentVersion, str, list[dict[str, str]]]]
    )

    def run(
        self,
        agent: AgentVersion,
        *,
        base_url: str,
        login: PortalLogin,
        tasks: Sequence[Mapping[str, str]],
        picture_each_step: bool = False,
    ) -> AgentResult:
        self.asked.append((agent, base_url, [dict(t) for t in tasks]))
        return self.result


class _Conversation:
    def __init__(self, text: str) -> None:
        self._text = text

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield LlmTextDelta(self._text)
        yield LlmTurnEnd("end")

    def add_tool_results(self, results: object) -> None:
        return None


@dataclass
class StubModel:
    """A model that proposes a fixed answer."""

    answer: str
    prompts: list[str] = field(default_factory=list[str])

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> _Conversation:
        self.prompts.append(messages[-1].content)
        return _Conversation(self.answer)


def model_steps(*steps: dict[str, object]) -> str:
    return "Here you are:\n" + json.dumps({"steps": list(steps)})


def desks_of(
    desk: BrowserAgentDesk,
) -> Callable[[UUID], AbstractAsyncContextManager[BrowserAgentDesk]]:
    @asynccontextmanager
    async def desks(_tenant: UUID) -> AsyncGenerator[BrowserAgentDesk]:
        yield desk

    return desks
