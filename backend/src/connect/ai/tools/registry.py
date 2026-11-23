"""Allowlisted tools. Registration is metadata only; nothing here executes a side effect."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    allowed_employees: frozenset[str]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def tools_for(self, employee: str) -> list[ToolSpec]:
        return [spec for spec in self._tools.values() if employee in spec.allowed_employees]

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)
