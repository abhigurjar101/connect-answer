"""A small, general browser worker: scripts as data, run in a fresh browser context.

See `script.py` for the step types, `runner.py` for how they run and how failures map to
the platform's outside-system errors, and `totp.py` for sign-in codes.
"""

from connect.integrations.browser.runner import (
    BrowserOptions,
    BrowserRunner,
    BrowserSession,
    RunResult,
    Screenshot,
)
from connect.integrations.browser.script import (
    InputFile,
    Inputs,
    PageMap,
    Script,
    ScriptError,
    Step,
)

__all__ = [
    "BrowserOptions",
    "BrowserRunner",
    "BrowserSession",
    "InputFile",
    "Inputs",
    "PageMap",
    "RunResult",
    "Screenshot",
    "Script",
    "ScriptError",
    "Step",
]
