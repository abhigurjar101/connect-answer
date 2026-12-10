"""A browser script is data: a list of typed steps, not code.

Each step names what it acts on by a KEY, looked up in a page map (key -> selector), so the
knowledge of a site's screens lives in one place and can be re-recorded without touching
the code. Values come from named inputs written as `{name}` (for example
`{order.last_name}`); selectors may use inputs too (for example a table row number). A
missing input or key is an error before the browser opens.
"""

from __future__ import annotations

import re
import string
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

StepKind = Literal[
    "goto",
    "fill",
    "click",
    "select",
    "wait_for",
    "read",
    "assert_text",
    "upload",
    "screenshot",
    "totp",
]

ReadWhat = Literal["text", "value", "attribute"]

_NAME = re.compile(r"^[a-z][a-z0-9_.]*$")


class ScriptError(ValueError):
    """The script, its page map or its inputs do not fit together. Found before the browser
    opens; a bug in the script or the caller, not a problem in the outside system."""


@dataclass(frozen=True, slots=True)
class Step:
    """One step. `name` is what logs and errors say; it never holds patient data.

    - goto: `value` is a path (joined to the base address) or a full address.
    - fill / select / totp: type `value` into `target` (for totp, `value` is the secret).
    - click / wait_for: act on, or wait for, `target`.
    - read: store the text, value or `attribute` of `target` into the variable `into`.
      With `optional`, a missing element stores "" after `timeout_s` instead of failing.
    - assert_text: `target` must contain `value`.
    - upload: attach the input file named `file` to the file field `target`.
    - screenshot: keep a picture of the page under `name`.

    `writes` marks a step after which something may have been saved in the outside system:
    a failure after it means the result is unknown, until the script that made it ends by
    reading what was saved (a script that went through makes the result known again).
    `denies_login` marks a step whose
    failure means the sign-in was refused.
    """

    kind: StepKind
    name: str
    target: str = ""
    value: str = ""
    into: str = ""
    read: ReadWhat = "text"
    attribute: str = ""
    file: str = ""
    optional: bool = False
    writes: bool = False
    denies_login: bool = False
    timeout_s: float | None = None


@dataclass(frozen=True, slots=True)
class Script:
    name: str
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class InputFile:
    """A file to upload, held in memory. Never written to disk."""

    name: str
    content_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class Inputs:
    """The named values and files a script is run with. Values may hold patient data and a
    password: they are never logged, and `repr` hides them."""

    values: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)
    files: Mapping[str, InputFile] = field(default_factory=dict[str, InputFile], repr=False)

    def with_values(self, more: Mapping[str, str]) -> Inputs:
        return Inputs({**self.values, **more}, self.files)


@dataclass(frozen=True, slots=True)
class PageMap:
    """Key -> selector for one outside system. A selector may use `{name}` inputs."""

    selectors: Mapping[str, str]

    def selector(self, key: str) -> str:
        try:
            return self.selectors[key]
        except KeyError:
            raise ScriptError(f"the page map has no key '{key}'") from None


def names_in(template: str) -> list[str]:
    """The `{name}` inputs a template uses."""
    found: list[str] = []
    for _text, name, _spec, _conversion in string.Formatter().parse(template):
        if name is not None:
            if not _NAME.match(name):
                raise ScriptError(f"'{name}' is not an input name")
            found.append(name)
    return found


def fill_in(template: str, values: Mapping[str, str]) -> str:
    """The template with its inputs put in. Inputs are plain text: no attribute access or
    formatting is done, so a value can never reach into an object."""
    out: list[str] = []
    for text, name, _spec, _conversion in string.Formatter().parse(template):
        out.append(text)
        if name is not None:
            if name not in values:
                raise ScriptError(f"the input '{name}' is missing")
            out.append(values[name])
    return "".join(out)


_NEEDS_TARGET: frozenset[StepKind] = frozenset(
    {"fill", "click", "select", "wait_for", "read", "assert_text", "upload", "totp"}
)


def check(script: Script, page_map: PageMap, inputs: Inputs) -> None:
    """Raise `ScriptError` when a step needs a key, input or file that is not there. Run
    before the browser opens."""
    for step in script.steps:
        where = f"script '{script.name}', step '{step.name}'"
        if step.kind in _NEEDS_TARGET:
            if not step.target:
                raise ScriptError(f"{where} needs a target")
            if step.target not in page_map.selectors:
                raise ScriptError(f"{where}: the page map has no key '{step.target}'")
            _need(names_in(page_map.selectors[step.target]), inputs, where)
        if step.kind == "read" and not step.into:
            raise ScriptError(f"{where} needs a variable to read into")
        if step.kind == "read" and step.read == "attribute" and not step.attribute:
            raise ScriptError(f"{where} needs an attribute name")
        if step.kind == "upload" and step.file not in inputs.files:
            raise ScriptError(f"{where}: the input file '{step.file}' is missing")
        if step.kind == "goto" and not step.value:
            raise ScriptError(f"{where} needs an address")
        _need(names_in(step.value), inputs, where)


def check_all(scripts: Iterable[tuple[Script, Inputs]], page_map: PageMap) -> None:
    for script, inputs in scripts:
        check(script, page_map, inputs)


def _need(names: Iterable[str], inputs: Inputs, where: str) -> None:
    for name in names:
        if name not in inputs.values:
            raise ScriptError(f"{where}: the input '{name}' is missing")
