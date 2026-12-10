"""Runs browser scripts with Playwright, in a fresh browser context for every session.

One session is one sign-in: a new browser and a new context, so no cookies are shared
between clients or between runs. Several scripts can run in one session (sign in, look for
the patient, then make the order), which is how a caller branches: the scripts stay data.

Safety:
- Only the hosts configured for the system are ever opened. Any other page, a redirect or a
  link included, is refused, and so is any other host's file unless it is listed.
- Logs carry step names and keys only. Values, page text and Playwright's own messages
  (which can quote the page) never reach a log or an error.
- Screenshots are returned as bytes for the caller to keep in sealed file storage. Nothing
  is written to disk.

Errors are the platform's outside-system errors:
- `NotConnected`: the sign-in was refused (a step marked `denies_login` failed).
- `NoAnswer`: a timeout or failure after a step marked `writes` went through: the result in
  the outside system is unknown.
- `OutsideSystemError`: any other failure before a write, such as a changed screen; the
  message names the step and its key, never the page text.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal
from urllib.parse import urljoin, urlsplit

import structlog

from connect.integrations.browser.script import (
    Inputs,
    PageMap,
    Script,
    ScriptError,
    Step,
    check,
    fill_in,
    names_in,
)
from connect.integrations.browser.totp import TotpSecretError, current_code
from connect.integrations.ports import NoAnswer, NotConnected, OutsideSystemError

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Locator, Page, Playwright, Route

_log = structlog.get_logger()

Outcome = Literal["done", "failed"]
FailureKind = Literal["", "not_connected", "unknown", "failed"]

_SAFE_IN_SELECTOR = re.compile(r"^[A-Za-z0-9_-]*$")
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True, slots=True)
class Screenshot:
    name: str
    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class RunResult:
    """What one script run did. `variables` may hold patient data: never log it."""

    script: str
    outcome: Outcome
    variables: dict[str, str] = field(default_factory=dict[str, str], repr=False)
    failed_step: str = ""
    failed_key: str = ""
    problem: str = ""
    failure: FailureKind = ""
    screenshots: tuple[Screenshot, ...] = field(default=(), repr=False)

    def check(self) -> RunResult:
        """Raise the platform error for a failed run; return the run when it went through."""
        if self.outcome == "done":
            return self
        if self.failure == "not_connected":
            raise NotConnected(self.problem)
        if self.failure == "unknown":
            raise NoAnswer(self.problem)
        raise OutsideSystemError(self.problem)


@dataclass(frozen=True, slots=True)
class BrowserOptions:
    base_url: str
    allowed_hosts: frozenset[str]
    """The only hosts pages may come from. Every other host is refused."""
    asset_hosts: frozenset[str] = frozenset()
    """Extra hosts the pages may load files (scripts, styles, fonts) from, but never open
    as a page. Recorded with the real screens."""
    step_timeout_s: float = 20.0
    total_timeout_s: float = 180.0
    headless: bool = True
    system: str = "the outside system"
    """How errors name the system, such as "Bonafide"."""
    optional_timeout_s: float | None = None
    """When set, the longest an optional read waits for its element (tests use a short
    one, so a "not found" answer is quick)."""


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


class _Failure(Exception):
    """Internal: a step failed. Carries only safe words."""

    def __init__(self, kind: FailureKind, problem: str) -> None:
        super().__init__(problem)
        self.kind: FailureKind = kind
        self.problem = problem


Launcher = Callable[["Playwright", BrowserOptions], "Browser"]


def launch_installed_chrome(playwright: Playwright, options: BrowserOptions) -> Browser:
    """The Chrome installed on the machine. No browser is ever downloaded."""
    return playwright.chromium.launch(channel="chrome", headless=options.headless)


class BrowserRunner:
    """Opens sessions for one outside system."""

    def __init__(
        self,
        options: BrowserOptions,
        page_map: PageMap,
        *,
        launcher: Launcher = launch_installed_chrome,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not options.allowed_hosts:
            raise ScriptError("a browser runner needs at least one allowed host")
        if host_of(options.base_url) not in options.allowed_hosts:
            raise ScriptError("the base address is not on the allowed hosts")
        self.options = options
        self.page_map = page_map
        self._launcher = launcher
        self._clock = clock

    def now(self) -> float:
        return self._clock()

    @contextmanager
    def session(self) -> Generator[BrowserSession]:
        """A fresh browser and context, closed afterwards whatever happens."""
        # Imported here: only a host that drives a browser needs Playwright installed.
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise OutsideSystemError("The browser worker is not installed on this host.") from None

        started = self.now()
        try:
            manager = sync_playwright().start()
        except PlaywrightError:
            raise OutsideSystemError("The browser worker could not start.") from None
        try:
            try:
                browser = self._launcher(manager, self.options)
            except PlaywrightError:
                raise OutsideSystemError("The browser worker could not start a browser.") from None
            try:
                context = browser.new_context(
                    accept_downloads=False,
                    service_workers="block",
                    base_url=self.options.base_url,
                )
                session = BrowserSession(self, context, started)
                context.route("**/*", session.guard)
                yield session
            finally:
                with suppress(PlaywrightError):
                    browser.close()
        finally:
            manager.stop()


class BrowserSession:
    """One signed-in visit. Not shared between clients or threads."""

    def __init__(self, runner: BrowserRunner, context: BrowserContext, started: float) -> None:
        self._runner = runner
        self._options = runner.options
        self._map = runner.page_map
        self._context = context
        self._started = started
        self._page: Page | None = None
        self.wrote = False
        """True once a step marked `writes` went through in this session."""
        self.refused: list[str] = []
        """Hosts a page tried to open and was refused. Hosts only, no paths."""
        self.screenshots: list[Screenshot] = []

    # ---- the domain allow-list ---------------------------------------------------

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme in ("data", "blob", "about"):
            return True
        if parts.scheme not in ("http", "https"):
            return False
        if parts.scheme == "http" and host not in _LOOPBACK:
            # Plain http only to this machine (the local fake in tests).
            return False
        return host in self._options.allowed_hosts

    def guard(self, route: Route) -> None:
        request = route.request
        if self.allowed(request.url):
            route.continue_()
            return
        host = host_of(request.url)
        navigation = request.is_navigation_request()
        if not navigation and host in self._options.asset_hosts:
            route.continue_()
            return
        if navigation:
            # A page outside the system: the session stops at its next step.
            self.refused.append(host)
        _log.warning("browser.refused", host=host, navigation=navigation)
        route.abort("blockedbyclient")

    # ---- running -----------------------------------------------------------------

    def page(self) -> Page:
        if self._page is None:
            self._page = self._context.new_page()
        return self._page

    def remaining(self) -> float:
        return self._options.total_timeout_s - (self._runner.now() - self._started)

    def run(self, script: Script, inputs: Inputs) -> RunResult:
        """Run a script. Never raises for a problem in the outside system: the result says
        what happened, and `RunResult.check()` turns a failure into the platform's error."""
        check(script, self._map, inputs)
        variables: dict[str, str] = {}
        shots_before = len(self.screenshots)
        _log.info("browser.script", script=script.name, steps=len(script.steps))
        for step in script.steps:
            _log.info("browser.step", script=script.name, step=step.name, key=step.target)
            try:
                self._step(script, step, inputs.with_values(variables), variables, inputs)
            except _Failure as failure:
                _log.warning(
                    "browser.step_failed",
                    script=script.name,
                    step=step.name,
                    key=step.target,
                    failure=failure.kind,
                )
                self._failure_picture(script, step)
                return RunResult(
                    script=script.name,
                    outcome="failed",
                    variables=variables,
                    failed_step=step.name,
                    failed_key=step.target,
                    problem=failure.problem,
                    failure=failure.kind,
                    screenshots=tuple(self.screenshots[shots_before:]),
                )
        # A script that went through has read back the result of any save it made (its
        # scripts end by reading it), so that result is known again.
        self.wrote = False
        return RunResult(
            script=script.name,
            outcome="done",
            variables=variables,
            screenshots=tuple(self.screenshots[shots_before:]),
        )

    def _timeout_ms(self, step: Step) -> float:
        left = self.remaining()
        if left <= 0:
            raise self._fail(step, "timeout", "took longer than the time allowed in total")
        wanted = step.timeout_s if step.timeout_s is not None else self._options.step_timeout_s
        cap = self._options.optional_timeout_s
        if step.optional and cap is not None:
            wanted = min(wanted, cap)
        return max(0.1, min(wanted, left)) * 1000

    def _selector(self, step: Step, values: Mapping[str, str]) -> str:
        template = self._map.selector(step.target)
        for name in names_in(template):
            if not _SAFE_IN_SELECTOR.match(str(values.get(name, ""))):
                # Only plain tokens (a row number, an id) go into a selector; patient
                # values go into fields, never into selectors.
                raise ScriptError(f"the input '{name}' cannot be used in a selector")
        return fill_in(template, values)

    def _fail(
        self, step: Step, why: Literal["timeout", "missing", "error"], words: str
    ) -> _Failure:
        system = self._options.system
        where = f"step '{step.name}'" + (f" ('{step.target}')" if step.target else "")
        if step.denies_login:
            return _Failure("not_connected", f"The sign-in to {system} was refused at {where}.")
        if self.wrote:
            return _Failure(
                "unknown",
                f"The result in {system} is unknown: {where} {words}, and a save before it "
                "may have gone through.",
            )
        if why == "missing":
            return _Failure(
                "failed",
                f"The {system} screen has changed or is slow: {where} {words}.",
            )
        return _Failure("failed", f"{system}: {where} {words}.")

    def _step(
        self,
        script: Script,
        step: Step,
        merged: Inputs,
        variables: dict[str, str],
        inputs: Inputs,
    ) -> None:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        values = dict(merged.values)
        self._after_navigation(step)
        timeout = self._timeout_ms(step)
        page = self.page()
        try:
            if step.kind == "goto":
                address = fill_in(step.value, values)
                url = urljoin(self._options.base_url, address)
                if not self.allowed(url):
                    self.refused.append(host_of(url))
                    _log.warning("browser.refused", host=host_of(url), navigation=True)
                    raise _Failure(
                        "failed",
                        f"Refused to open a page outside {self._options.system} at step "
                        f"'{step.name}'.",
                    )
                page.goto(url, timeout=timeout, wait_until="domcontentloaded")
                self._after_navigation(step)
                return
            if step.kind == "screenshot":
                self.screenshots.append(
                    Screenshot(f"{script.name}.{step.name}", page.screenshot(timeout=timeout))
                )
                return
            locator = page.locator(self._selector(step, values)).first
            if step.kind == "read" and step.optional:
                try:
                    locator.wait_for(state="attached", timeout=timeout)
                except PlaywrightTimeout:
                    variables[step.into] = ""
                    return
            if step.kind == "fill":
                locator.fill(fill_in(step.value, values), timeout=timeout)
            elif step.kind == "totp":
                try:
                    code = current_code(fill_in(step.value, values))
                except TotpSecretError:
                    raise _Failure(
                        "not_connected",
                        f"The sign-in code secret for {self._options.system} is not valid.",
                    ) from None
                locator.fill(code, timeout=timeout)
            elif step.kind == "select":
                locator.select_option(fill_in(step.value, values), timeout=timeout)
            elif step.kind == "click":
                locator.click(timeout=timeout)
                if step.writes:
                    self.wrote = True
                self._after_navigation(step)
            elif step.kind == "wait_for":
                locator.wait_for(state="visible", timeout=timeout)
            elif step.kind == "read":
                variables[step.into] = self._read(locator, step, timeout).strip()
            elif step.kind == "assert_text":
                expected = fill_in(step.value, values)
                found = locator.inner_text(timeout=timeout)
                if expected not in found:
                    raise self._fail(step, "error", "did not show the expected text")
            elif step.kind == "upload":
                file = inputs.files[step.file]
                locator.set_input_files(
                    {"name": file.name, "mimeType": file.content_type, "buffer": file.data},
                    timeout=timeout,
                )
        except _Failure:
            raise
        except PlaywrightTimeout:
            if step.kind == "goto":
                raise self._fail(step, "timeout", "timed out loading the page") from None
            raise self._fail(step, "missing", "was not found in time") from None
        except PlaywrightError:
            if step.kind == "click" and step.writes:
                # The click may have gone through before the page failed.
                self.wrote = True
            raise self._fail(step, "error", "failed in the browser") from None
        except ScriptError:
            raise

    def _after_navigation(self, step: Step) -> None:
        if self.refused:
            raise _Failure(
                "unknown" if self.wrote else "failed",
                f"Refused to open a page outside {self._options.system} (at step '{step.name}').",
            )

    def _read(self, locator: Locator, step: Step, timeout: float) -> str:
        if step.read == "value":
            return str(locator.input_value(timeout=timeout))
        if step.read == "attribute":
            return str(locator.get_attribute(step.attribute, timeout=timeout) or "")
        return str(locator.inner_text(timeout=timeout))

    def _failure_picture(self, script: Script, step: Step) -> None:
        """A picture of the screen where a step failed, for a person to look at. Best effort,
        and only kept by the caller in sealed storage."""
        from playwright.sync_api import Error as PlaywrightError

        if self._page is None:
            return
        with suppress(PlaywrightError):
            picture = self._page.screenshot(timeout=3000)
            self.screenshots.append(Screenshot(f"{script.name}.{step.name}.failed", picture))
