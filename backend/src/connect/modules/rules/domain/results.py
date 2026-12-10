"""One result vocabulary for every check engine (master prompt v4, section 8).

Each engine keeps its own words, unchanged: an order check is passed, failed, skipped or
not available; an Intake requirement is pass, fail or needs review; a policy check is pass,
fail or review (a requirement's outcome pass, fail or unknown); a custom check is pass,
fail or needs review; a claim scrub check either finds something or does not. This module
maps each to one shared result, shown beside the engine's own word and kept with each
check run:

- `pass`: the check ran and its condition holds;
- `fail`: the check ran and its condition does not hold;
- `review`: the check ran and a person must decide (a fact is not known, or the engine
  asked for review). A missing fact is never a pass;
- `not_applicable`: the check does not apply to this record (a self-pay order skips an
  insurance check);
- `not_run`: nothing carried the check out (not available yet, not connected, or the
  record is frozen).

The mapping never changes an engine's result: it is a second name for the same answer.
"""

from __future__ import annotations

from typing import Literal, get_args

from connect.platform.common.errors import ValidationError

Result = Literal["pass", "fail", "review", "not_applicable", "not_run"]
RESULTS: tuple[Result, ...] = get_args(Result)
RESULT_LABEL: dict[str, str] = {
    "pass": "Pass",
    "fail": "Fail",
    "review": "Review",
    "not_applicable": "Not applicable",
    "not_run": "Not run",
}

Engine = Literal["order_check", "intake", "policy", "custom", "scrub"]
ENGINES: tuple[Engine, ...] = get_args(Engine)

ENGINE_WORDS: dict[str, dict[str, Result]] = {
    "order_check": {
        "passed": "pass",
        "failed": "fail",
        "skipped": "not_applicable",
        "not_available": "not_run",
    },
    "intake": {"pass": "pass", "fail": "fail", "needs_review": "review"},
    "policy": {"pass": "pass", "fail": "fail", "review": "review", "unknown": "review"},
    "custom": {"pass": "pass", "fail": "fail", "needs_review": "review"},
    "scrub": {"clear": "pass", "found": "fail", "off": "not_run"},
}
"""Each engine's own words, and the shared result each one means."""

NOT_RUN_DETAILS: tuple[str, ...] = ("not connected", "not checked")
"""How an order check says it could not read its source. It still fails (and blocks when it
is an error); the shared result says it did not run."""


def result_of(engine: str, word: str, detail: str = "") -> Result:
    """The shared result for an engine's own word. An order check that failed only because
    its source is not connected did not run: it is `not_run`, never a pass."""
    words = ENGINE_WORDS.get(engine)
    if words is None:
        raise ValidationError(f"{engine} is not a check engine")
    found = words.get(word)
    if found is None:
        raise ValidationError(f"{word} is not a result of {engine}")
    if engine == "order_check" and found == "fail" and detail.startswith(NOT_RUN_DETAILS):
        return "not_run"
    return found


def result_from(value: object) -> Result:
    for result in RESULTS:
        if result == value:
            return result
    raise ValidationError("a result is pass, fail, review, not applicable or not run")
