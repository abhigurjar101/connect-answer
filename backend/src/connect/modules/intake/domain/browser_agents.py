"""Browser agents: a client's own scripts for the browser worker, kept as data per client.

A browser agent drives one outside website (a Medicare contractor's portal, a payer's
portal, the client's order system, a referral site) with the client's own login. It is
data, never code: steps of a fixed list of kinds, a page map of key to selector, and the
names of the inputs it is given. The browser worker (`integrations/browser`) runs it.

Versions:
- Every change is a new draft. A draft never runs outside the studio's test run.
- Only an approved version runs from an order, and only while the agent is switched on.
- Approving needs an owner or an administrator. Approving a draft retires the version that
  was approved before. A draft made from a built-in template keeps the mark "placeholder
  selectors" until a person records the real screens; it cannot be approved before that.

An agent has three lists of steps:
- `sign_in`: run once, first. Steps marked `when_code` run only when the login has a
  sign-in code secret.
- `steps`: the task. It may read `rows.count`, the number of result rows on the page.
- `row_steps`: run once for each result row, with `{row.index}` from 1.

What a run keeps (`AgentRun`): when, which version, who or what started it, the outcome,
the failed step's key, how long it took and its screenshots (in the client's file store).
It never keeps page text or the inputs. The values it read into named outputs are sealed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID, uuid4

from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

TargetSystem = Literal["bonafide", "mycgs", "noridian", "parachute", "payer_portal", "other"]
TARGET_SYSTEMS: tuple[TargetSystem, ...] = get_args(TargetSystem)
TARGET_LABEL: dict[TargetSystem, str] = {
    "bonafide": "Bonafide",
    "mycgs": "myCGS (Medicare, CGS)",
    "noridian": "Noridian Medicare Portal",
    "parachute": "Parachute Health",
    "payer_portal": "A payer portal",
    "other": "Other website",
}

Purpose = Literal["same_or_similar", "eligibility", "fax_pull", "order_entry", "custom"]
PURPOSES: tuple[Purpose, ...] = get_args(Purpose)
PURPOSE_LABEL: dict[Purpose, str] = {
    "same_or_similar": "Same or Similar",
    "eligibility": "Eligibility",
    "fax_pull": "Pull referrals",
    "order_entry": "Order entry",
    "custom": "Other task",
}

AgentStatus = Literal["draft", "approved", "retired"]
AGENT_STATUSES: tuple[AgentStatus, ...] = get_args(AgentStatus)

AgentStepKind = Literal[
    "goto", "fill", "click", "select", "wait_for", "read", "assert_text", "screenshot", "totp"
]
AGENT_STEP_KINDS: tuple[AgentStepKind, ...] = get_args(AgentStepKind)
STEP_KIND_LABEL: dict[AgentStepKind, str] = {
    "goto": "Open a page",
    "fill": "Type into a field",
    "click": "Click",
    "select": "Choose in a list",
    "wait_for": "Wait for",
    "read": "Read into an output",
    "assert_text": "Check the text",
    "screenshot": "Take a screenshot",
    "totp": "Type the sign-in code",
}
ReadWhat = Literal["text", "value", "attribute"]
READ_WHATS: tuple[ReadWhat, ...] = get_args(ReadWhat)
Section = Literal["sign_in", "steps", "row_steps"]
SECTIONS: tuple[Section, ...] = get_args(Section)
SECTION_LABEL: dict[Section, str] = {
    "sign_in": "Sign in",
    "steps": "Task",
    "row_steps": "Each result row",
}

Trigger = Literal["case_step", "person", "test", "login_test"]
TRIGGER_LABEL: dict[Trigger, str] = {
    "case_step": "An order's step",
    "person": "A person",
    "test": "Test run in the studio",
    "login_test": "Sign-in test on Connections",
}
RunOutcome = Literal["done", "failed", "not_connected", "unknown"]
OUTCOME_LABEL: dict[RunOutcome, str] = {
    "done": "Done",
    "failed": "Failed",
    "not_connected": "Sign-in refused or no login",
    "unknown": "Result unknown",
}

LOGIN_INPUTS: tuple[str, ...] = ("login.username", "login.password", "login.totp_secret")
"""Given from the client's stored login. Only sign-in steps may use them."""
ROW_INDEX = "row.index"
ROW_COUNT = "rows.count"
MAX_ROWS = 50
"""Result rows read at most; more are left for a person."""

SNS_INPUTS: tuple[str, ...] = (
    "member.mbi",
    "member.first_name",
    "member.last_name",
    "member.birth_date",
    "member.birth_date_iso",
    "hcpcs",
)
"""What the Same or Similar check gives an agent: the Medicare number, the name, the birth
date as MM/DD/YYYY (and as YYYY-MM-DD), and one HCPCS code (the task runs once per code)."""
SNS_ROW_OUTPUTS: tuple[str, ...] = ("row.hcpcs", "row.date_of_service", "row.supplier")
"""What a Same or Similar agent reads from each result row. `row.hcpcs` is required."""

MAX_NAME = 120
MAX_TEXT = 1000
MAX_HOSTS = 5
MAX_KEYS = 200
MAX_SELECTOR = 500
MAX_STEPS = 100
MAX_INPUTS = 30
MIN_TIMEOUT_S = 0.5
MAX_TIMEOUT_S = 120.0
DEFAULT_RETENTION_DAYS = 90
MAX_RETENTION_DAYS = 3650

_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")
_KEY = re.compile(r"^[a-z][a-z0-9_.]{0,79}$")
_INPUT = re.compile(r"^[a-z][a-z0-9_.]{0,59}$")
_STEP_KEY = re.compile(r"^[a-z][a-z0-9 _.-]{0,59}$")
_NAME_IN = re.compile(r"\{([^{}]*)\}")
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_NEEDS_TARGET: frozenset[AgentStepKind] = frozenset(
    {"fill", "click", "select", "wait_for", "read", "assert_text", "totp"}
)


@dataclass(frozen=True, slots=True)
class AgentStep:
    """One step. `key` names it in logs, errors and the run history: never patient data."""

    kind: AgentStepKind
    key: str
    target: str = ""
    """A key of the page map."""
    value: str = ""
    """What to type or choose, or the address to open. `{name}` puts in an input."""
    into: str = ""
    """For `read`: the output the value goes into."""
    read: ReadWhat = "text"
    attribute: str = ""
    optional: bool = False
    """For `read`: a missing element reads as empty instead of failing."""
    writes: bool = False
    """Something may be saved in the outside system once this step went through."""
    denies_login: bool = False
    """A failure here means the sign-in was refused."""
    when_code: bool = False
    """Run only when the login has a sign-in code secret."""
    timeout_s: float | None = None


@dataclass(frozen=True, slots=True)
class AgentVersion:
    id: UUID
    tenant_id: UUID
    agent_id: UUID
    """The same for every version of one agent."""
    version: int
    name: str
    system: TargetSystem
    purpose: Purpose
    allowed_hosts: tuple[str, ...]
    start_url: str
    page_map: Mapping[str, str]
    sign_in: tuple[AgentStep, ...] = ()
    steps: tuple[AgentStep, ...] = ()
    row_steps: tuple[AgentStep, ...] = ()
    inputs: tuple[str, ...] = ()
    status: AgentStatus = "draft"
    enabled: bool = False
    placeholder: bool = False
    """True while the selectors are the built-in template's guesses."""
    description: str = ""
    template: str = ""
    created_by: UUID | None = None
    created_at: datetime | None = None
    approved_by: UUID | None = None
    approved_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def writes_data(self) -> bool:
        """True when any step may save something in the outside system."""
        return any(step.writes for step in self.all_steps())

    @property
    def outputs(self) -> tuple[str, ...]:
        """The outputs the agent reads, in order, once each."""
        seen: list[str] = []
        for step in self.all_steps():
            if step.kind == "read" and step.into and step.into not in seen:
                seen.append(step.into)
        return tuple(seen)

    @property
    def login_portal(self) -> str:
        """The name the client's login for this website is kept under."""
        return self.system

    def all_steps(self) -> tuple[AgentStep, ...]:
        return (*self.sign_in, *self.steps, *self.row_steps)

    def section(self, name: Section) -> tuple[AgentStep, ...]:
        return {"sign_in": self.sign_in, "steps": self.steps, "row_steps": self.row_steps}[name]


@dataclass(frozen=True, slots=True)
class AgentRun:
    """One run, as the history keeps it. No page text and no inputs: only safe words, and
    the outputs sealed apart (`RunOutputs`)."""

    id: UUID
    tenant_id: UUID
    agent_id: UUID
    agent_name: str
    version: int
    trigger: Trigger
    started_at: datetime
    duration_ms: int
    outcome: RunOutcome
    failed_step: str = ""
    failed_key: str = ""
    problem: str = ""
    """The browser worker's words: they name the step and key, never the page."""
    case_id: UUID | None = None
    user_id: UUID | None = None
    screenshots: tuple[str, ...] = ()
    """File store keys of the screenshots."""
    steps_done: tuple[str, ...] = ()
    """The keys of the steps that went through, in order (for the studio)."""


@dataclass(frozen=True, slots=True)
class RunOutputs:
    """What a run read into named outputs. Sealed: it may hold patient data."""

    values: Mapping[str, str] = field(default_factory=dict[str, str])
    rows: tuple[Mapping[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class RunSettings:
    retention_days: int = DEFAULT_RETENTION_DAYS


# ---- reading and checking -----------------------------------------------------------


def _text(value: object, what: str, limit: int, *, required: bool = True) -> str:
    text = " ".join(str(value if value is not None else "").split())
    if required and not text:
        raise ValidationError(f"{what} is required")
    if len(text) > limit:
        raise ValidationError(f"{what} is longer than {limit} characters")
    return text


def _choice[T: str](value: object, options: Sequence[T], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{what} is not one of the choices")


def host_of(url: str) -> str:
    match = re.match(r"^[a-z][a-z0-9+.-]*://([^/:?#]+)", url.strip(), re.IGNORECASE)
    return match.group(1).lower() if match else ""


def scheme_of(url: str) -> str:
    return url.strip().split("://", 1)[0].lower() if "://" in url else ""


def names_in(template: str) -> list[str]:
    return [name.strip() for name in _NAME_IN.findall(template)]


def clean_hosts(raw: Iterable[object]) -> tuple[str, ...]:
    hosts: list[str] = []
    for item in raw:
        host = str(item).strip().lower()
        if not host:
            continue
        if not _HOST.match(host):
            raise ValidationError(f"'{host[:60]}' is not a host name (like portal.example.com)")
        if host not in hosts:
            hosts.append(host)
    if not hosts:
        raise ValidationError("name at least one allowed host")
    if len(hosts) > MAX_HOSTS:
        raise ValidationError(f"name at most {MAX_HOSTS} allowed hosts")
    return tuple(hosts)


def url_allowed(url: str, hosts: Iterable[str]) -> bool:
    """A page address the agent may open: https on an allowed host, or plain http only to
    this machine (the local fakes in tests)."""
    host, scheme = host_of(url), scheme_of(url)
    if host not in set(hosts):
        return False
    return scheme == "https" or (scheme == "http" and host in _LOOPBACK)


def step_of(raw: object) -> AgentStep:
    if not isinstance(raw, Mapping):
        raise ValidationError("each step is an object")
    item = cast(Mapping[str, Any], raw)
    kind = _choice(item.get("kind"), AGENT_STEP_KINDS, "a step's kind")
    key = _text(item.get("key"), "a step's key", 60).lower()
    timeout = item.get("timeout_s")
    timeout_s: float | None = None
    if timeout not in (None, ""):
        if isinstance(timeout, bool) or not isinstance(timeout, int | float | str):
            raise ValidationError(f"the time limit of step '{key}' is a number of seconds")
        try:
            timeout_s = float(timeout)
        except ValueError:
            raise ValidationError(
                f"the time limit of step '{key}' is a number of seconds"
            ) from None
    flags: dict[str, bool] = {}
    for flag in ("optional", "writes", "denies_login", "when_code"):
        got = item.get(flag, False)
        if not isinstance(got, bool):
            raise ValidationError(f"say yes or no for '{flag}' on step '{key}'")
        flags[flag] = got
    return AgentStep(
        kind=kind,
        key=key,
        target=str(item.get("target") or "").strip(),
        value=str(item.get("value") or ""),
        into=str(item.get("into") or "").strip(),
        read=_choice(item.get("read") or "text", READ_WHATS, f"what step '{key}' reads"),
        attribute=str(item.get("attribute") or "").strip(),
        optional=flags["optional"],
        writes=flags["writes"],
        denies_login=flags["denies_login"],
        when_code=flags["when_code"],
        timeout_s=timeout_s,
    )


def step_json(step: AgentStep) -> dict[str, Any]:
    return {
        "kind": step.kind,
        "key": step.key,
        "target": step.target,
        "value": step.value,
        "into": step.into,
        "read": step.read,
        "attribute": step.attribute,
        "optional": step.optional,
        "writes": step.writes,
        "denies_login": step.denies_login,
        "when_code": step.when_code,
        "timeout_s": step.timeout_s,
    }


def steps_of(raw: object, what: str) -> tuple[AgentStep, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list | tuple):
        raise ValidationError(f"{what} is a list")
    return tuple(step_of(item) for item in cast(Sequence[object], raw))


def page_map_of(raw: object) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValidationError("the page map is a list of keys and selectors")
    found: dict[str, str] = {}
    for key, selector in cast(Mapping[object, object], raw).items():
        name = str(key).strip()
        if not _KEY.match(name):
            raise ValidationError(
                f"'{name[:60]}' is not a page map key: lower case letters, digits, dots and "
                "underscores, starting with a letter"
            )
        text = str(selector or "").strip()
        if not text:
            raise ValidationError(f"the page map key '{name}' needs a selector")
        if len(text) > MAX_SELECTOR:
            raise ValidationError(f"the selector of '{name}' is too long")
        found[name] = text
    if len(found) > MAX_KEYS:
        raise ValidationError(f"a page map holds at most {MAX_KEYS} keys")
    return found


def inputs_of(raw: object) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list | tuple):
        raise ValidationError("the inputs are a list of names")
    names: list[str] = []
    for item in cast(Sequence[object], raw):
        name = str(item).strip()
        if not name:
            continue
        if not _INPUT.match(name):
            raise ValidationError(
                f"'{name[:60]}' is not an input name: lower case letters, digits, dots and "
                "underscores, starting with a letter"
            )
        if name.startswith(("login.", "row.", "rows.")):
            raise ValidationError(f"'{name}' is given by Connect Answer; do not list it")
        if name not in names:
            names.append(name)
    if len(names) > MAX_INPUTS:
        raise ValidationError(f"an agent takes at most {MAX_INPUTS} inputs")
    return tuple(names)


def check_agent(agent: AgentVersion) -> None:
    """Refuse an agent the browser worker could not run safely. The words say what to fix."""
    _text(agent.name, "the name", MAX_NAME)
    clean_hosts(agent.allowed_hosts)
    if not url_allowed(agent.start_url, agent.allowed_hosts):
        raise ValidationError(
            "the start address must be https on one of the allowed hosts (plain http only "
            "to this machine)"
        )
    steps = agent.all_steps()
    if not agent.steps:
        raise ValidationError("the task needs at least one step")
    if len(steps) > MAX_STEPS:
        raise ValidationError(f"an agent has at most {MAX_STEPS} steps")
    for section in SECTIONS:
        keys = [step.key for step in agent.section(section)]
        doubles = sorted({key for key in keys if keys.count(key) > 1})
        if doubles:
            raise ValidationError(
                f"two steps in '{SECTION_LABEL[section]}' have the key '{doubles[0]}'"
            )
    known: set[str] = set(agent.inputs)
    for section in SECTIONS:
        if section == "row_steps":
            known.add(ROW_INDEX)
        for step in agent.section(section):
            _check_step(agent, section, step, known)
            if step.kind == "read":
                known.add(step.into)
    if agent.row_steps and ROW_COUNT not in {s.into for s in agent.steps if s.kind == "read"}:
        raise ValidationError(
            f"steps for each result row need the task to read '{ROW_COUNT}' (how many rows)"
        )


def _check_step(agent: AgentVersion, section: Section, step: AgentStep, known: set[str]) -> None:
    where = f"step '{step.key}' in '{SECTION_LABEL[section]}'"
    if not _STEP_KEY.match(step.key):
        raise ValidationError(
            f"{where}: a step key is plain words in lower case (letters, digits, spaces)"
        )
    if step.kind in _NEEDS_TARGET:
        if not step.target:
            raise ValidationError(f"{where} needs a page map key")
        if step.target not in agent.page_map:
            raise ValidationError(f"{where}: the page map has no key '{step.target}'")
        for name in names_in(agent.page_map[step.target]):
            if name != ROW_INDEX:
                raise ValidationError(
                    f"the selector of '{step.target}' may use only {{{ROW_INDEX}}}: patient "
                    "values go into fields, never into selectors"
                )
            if section != "row_steps":
                raise ValidationError(f"{where}: {{{ROW_INDEX}}} is only known in row steps")
    if step.kind == "read":
        if not step.into or not _INPUT.match(step.into):
            raise ValidationError(f"{where} needs an output name to read into")
        if step.into.startswith("login."):
            raise ValidationError(f"{where} cannot read into a login value")
        if step.read == "attribute" and not step.attribute:
            raise ValidationError(f"{where} needs an attribute name")
    if step.kind == "goto":
        if not step.value.strip():
            raise ValidationError(f"{where} needs an address")
        if "://" in step.value and not url_allowed(step.value, agent.allowed_hosts):
            raise ValidationError(f"{where} opens a page outside the allowed hosts")
    if step.kind == "totp" and step.value.strip() != "{login.totp_secret}":
        raise ValidationError(f"{where}: the sign-in code step types {{login.totp_secret}}")
    if step.kind in ("fill", "select", "assert_text") and not step.value:
        raise ValidationError(f"{where} needs a value")
    if step.timeout_s is not None and not MIN_TIMEOUT_S <= step.timeout_s <= MAX_TIMEOUT_S:
        raise ValidationError(
            f"{where}: the time limit is between {MIN_TIMEOUT_S:g} and {MAX_TIMEOUT_S:g} seconds"
        )
    if section == "sign_in" and step.writes:
        raise ValidationError(f"{where}: signing in saves nothing, so it cannot be marked writes")
    if step.when_code and section != "sign_in":
        raise ValidationError(f"{where}: 'only with a sign-in code' is for sign-in steps")
    for name in names_in(step.value):
        if name in LOGIN_INPUTS:
            if section != "sign_in":
                raise ValidationError(f"{where}: login values are used only to sign in")
            continue
        if name not in known:
            raise ValidationError(
                f"{where} uses '{{{name}}}', which is not an input or an output read before it"
            )


def approval_problems(agent: AgentVersion) -> list[str]:
    """Why this draft cannot be approved yet, in plain words. Empty: it can be."""
    problems: list[str] = []
    try:
        check_agent(agent)
    except ValidationError as error:
        problems.append(str(error))
    if agent.placeholder:
        problems.append(
            "The selectors are the built-in template's placeholders. Record them against the "
            "real screens with the client's login, then mark them recorded."
        )
    if agent.purpose == "same_or_similar":
        if agent.writes_data:
            problems.append("A Same or Similar agent only reads: no step may be marked writes.")
        extra = [name for name in agent.inputs if name not in SNS_INPUTS]
        if extra:
            problems.append(
                "A Same or Similar agent is given only these inputs: "
                f"{', '.join(SNS_INPUTS)}. Remove: {', '.join(extra)}."
            )
        if agent.system not in ("mycgs", "noridian"):
            problems.append("A Same or Similar agent targets myCGS or Noridian.")
        if "row.hcpcs" not in {s.into for s in agent.row_steps if s.kind == "read"}:
            problems.append("A Same or Similar agent reads 'row.hcpcs' from each result row.")
    return problems


# ---- versions -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AgentDraft:
    """What a person edits. Everything else on a version is kept by the rules here."""

    name: str
    system: TargetSystem
    purpose: Purpose
    allowed_hosts: tuple[str, ...]
    start_url: str
    page_map: Mapping[str, str]
    sign_in: tuple[AgentStep, ...] = ()
    steps: tuple[AgentStep, ...] = ()
    row_steps: tuple[AgentStep, ...] = ()
    inputs: tuple[str, ...] = ()
    description: str = ""
    placeholder: bool = False


def draft_of(body: Mapping[str, Any]) -> AgentDraft:
    """An edit from the studio. A part that does not read is refused, with what to fix."""
    hosts_raw = body.get("allowed_hosts")
    if not isinstance(hosts_raw, list | tuple):
        raise ValidationError("the allowed hosts are a list")
    placeholder = body.get("placeholder", False)
    if not isinstance(placeholder, bool):
        raise ValidationError("say yes or no for the placeholder selectors")
    return AgentDraft(
        name=_text(body.get("name"), "the name", MAX_NAME),
        system=_choice(body.get("system"), TARGET_SYSTEMS, "the website"),
        purpose=_choice(body.get("purpose") or "custom", PURPOSES, "what the agent is for"),
        allowed_hosts=clean_hosts(cast(Sequence[object], hosts_raw)),
        start_url=_text(body.get("start_url"), "the start address", 500),
        page_map=page_map_of(body.get("page_map")),
        sign_in=steps_of(body.get("sign_in"), "the sign-in steps"),
        steps=steps_of(body.get("steps"), "the task steps"),
        row_steps=steps_of(body.get("row_steps"), "the steps for each row"),
        inputs=inputs_of(body.get("inputs")),
        description=_text(body.get("description"), "the description", MAX_TEXT, required=False),
        placeholder=placeholder,
    )


def new_agent(
    tenant_id: UUID, draft: AgentDraft, *, by: UUID, now: datetime, template: str = ""
) -> AgentVersion:
    """Version 1 of a new agent, a draft."""
    agent = AgentVersion(
        id=uuid4(),
        tenant_id=tenant_id,
        agent_id=uuid4(),
        version=1,
        name=draft.name,
        system=draft.system,
        purpose=draft.purpose,
        allowed_hosts=draft.allowed_hosts,
        start_url=draft.start_url,
        page_map=dict(draft.page_map),
        sign_in=draft.sign_in,
        steps=draft.steps,
        row_steps=draft.row_steps,
        inputs=draft.inputs,
        placeholder=draft.placeholder,
        description=draft.description,
        template=template,
        created_by=by,
        created_at=now,
        updated_at=now,
    )
    check_agent(agent)
    return agent


def save_draft(
    versions: Sequence[AgentVersion], draft: AgentDraft, *, by: UUID, now: datetime
) -> AgentVersion:
    """A change to an agent. It goes into the agent's open draft, or a new draft version
    when none is open: an approved version is never changed."""
    if not versions:
        raise ValidationError("no such agent")
    newest = max(versions, key=lambda v: v.version)
    open_draft = next((v for v in versions if v.status == "draft"), None)
    base = open_draft or newest
    changed = replace(
        base,
        id=base.id if open_draft is not None else uuid4(),
        version=base.version if open_draft is not None else newest.version + 1,
        name=draft.name,
        system=draft.system,
        purpose=draft.purpose,
        allowed_hosts=draft.allowed_hosts,
        start_url=draft.start_url,
        page_map=dict(draft.page_map),
        sign_in=draft.sign_in,
        steps=draft.steps,
        row_steps=draft.row_steps,
        inputs=draft.inputs,
        description=draft.description,
        # Once recorded, a version cannot become a placeholder again by an edit.
        placeholder=draft.placeholder and base.placeholder,
        status="draft",
        enabled=False,
        created_by=by if open_draft is None else base.created_by,
        created_at=now if open_draft is None else base.created_at,
        approved_by=None,
        approved_at=None,
        updated_at=now,
    )
    check_agent(changed)
    return changed


def approve(
    versions: Sequence[AgentVersion],
    version_id: UUID,
    *,
    by: UUID,
    administrator: bool,
    now: datetime,
) -> list[AgentVersion]:
    """Approve a draft. Only an owner or an administrator may. The version approved before
    is retired; the switch (on or off) carries over from it. Returns the versions changed."""
    if not administrator:
        raise PermissionDeniedError("only an owner or an administrator approves a browser agent")
    target = next((v for v in versions if v.id == version_id), None)
    if target is None:
        raise ValidationError("no such version")
    if target.status != "draft":
        raise ConflictError("only a draft can be approved")
    problems = approval_problems(target)
    if problems:
        raise ValidationError(" ".join(problems))
    before = next((v for v in versions if v.status == "approved"), None)
    changed: list[AgentVersion] = []
    if before is not None:
        changed.append(replace(before, status="retired", enabled=False, updated_at=now))
    changed.append(
        replace(
            target,
            status="approved",
            enabled=before.enabled if before is not None else False,
            approved_by=by,
            approved_at=now,
            updated_at=now,
        )
    )
    return changed


def retire(version: AgentVersion, *, administrator: bool, now: datetime) -> AgentVersion:
    if version.status == "approved" and not administrator:
        raise PermissionDeniedError("only an owner or an administrator retires an approved agent")
    if version.status == "retired":
        raise ConflictError("this version is retired already")
    return replace(version, status="retired", enabled=False, updated_at=now)


def switch(version: AgentVersion, on: bool, *, administrator: bool, now: datetime) -> AgentVersion:
    """Switch the approved version on or off."""
    if not administrator:
        raise PermissionDeniedError("only an owner or an administrator switches an agent")
    if version.status != "approved":
        raise ConflictError("only the approved version can be switched on or off")
    return replace(version, enabled=on, updated_at=now)


def runnable(versions: Iterable[AgentVersion]) -> AgentVersion | None:
    """The version that runs from an order: the approved one, when it is switched on."""
    return next((v for v in versions if v.status == "approved" and v.enabled), None)


def clean_retention(days: object) -> RunSettings:
    if isinstance(days, bool) or not isinstance(days, int):
        raise ValidationError("keep runs for a whole number of days")
    if not 1 <= days <= MAX_RETENTION_DAYS:
        raise ValidationError(f"keep runs for between 1 and {MAX_RETENTION_DAYS} days")
    return RunSettings(retention_days=days)


# ---- proposals from the model -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StepChange:
    """One line of a proposal's difference from the current steps."""

    change: Literal["same", "added", "removed", "changed"]
    key: str
    before: AgentStep | None = None
    after: AgentStep | None = None


def step_diff(before: Sequence[AgentStep], after: Sequence[AgentStep]) -> list[StepChange]:
    """What a proposal changes in one list of steps, matched by key, in the proposal's
    order with removed steps at the end."""
    old = {step.key: step for step in before}
    lines: list[StepChange] = []
    for step in after:
        was = old.get(step.key)
        if was is None:
            lines.append(StepChange("added", step.key, None, step))
        elif was == step:
            lines.append(StepChange("same", step.key, was, step))
        else:
            lines.append(StepChange("changed", step.key, was, step))
    kept = {step.key for step in after}
    lines.extend(StepChange("removed", s.key, s, None) for s in before if s.key not in kept)
    return lines


# ---- built-in templates -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AgentTemplate:
    key: str
    name: str
    description: str
    draft: AgentDraft


def _s(kind: AgentStepKind, key: str, target: str = "", value: str = "", **more: Any) -> AgentStep:
    return AgentStep(kind=kind, key=key, target=target, value=value, **more)


def _sign_in() -> tuple[AgentStep, ...]:
    return (
        _s("goto", "open sign-in", value="/login"),
        _s("fill", "type user name", "login.username", "{login.username}"),
        _s("fill", "type password", "login.password", "{login.password}"),
        _s("click", "sign in", "login.submit"),
        _s(
            "totp",
            "type sign-in code",
            "login.code",
            "{login.totp_secret}",
            denies_login=True,
            when_code=True,
        ),
        _s("click", "verify code", "login.code_submit", denies_login=True, when_code=True),
        _s("wait_for", "check signed in", "login.done", denies_login=True, timeout_s=15.0),
    )


_LOGIN_MAP = {
    "login.username": "#username",
    "login.password": "#password",
    "login.submit": "#sign-in",
    "login.code": "#code",
    "login.code_submit": "#verify",
    "login.done": "#signed-in",
}


def _sns_draft(system: TargetSystem, name: str, host: str, path: str) -> AgentDraft:
    return AgentDraft(
        name=name,
        system=system,
        purpose="same_or_similar",
        allowed_hosts=(host,),
        start_url=f"https://{host}/",
        page_map={
            **_LOGIN_MAP,
            "sns.mbi": "#sns-mbi",
            "sns.last_name": "#sns-last-name",
            "sns.first_name": "#sns-first-name",
            "sns.birth_date": "#sns-dob",
            "sns.hcpcs": "#sns-hcpcs",
            "sns.submit": "#sns-search",
            "sns.results": "#sns-results",
            "sns.row_hcpcs": "#sns-results tr.result:nth-child({row.index}) .hcpcs",
            "sns.row_date": "#sns-results tr.result:nth-child({row.index}) .dos",
            "sns.row_supplier": "#sns-results tr.result:nth-child({row.index}) .supplier",
        },
        sign_in=_sign_in(),
        steps=(
            _s("goto", "open same or similar", value=path),
            _s("fill", "type medicare number", "sns.mbi", "{member.mbi}"),
            _s("fill", "type last name", "sns.last_name", "{member.last_name}"),
            _s("fill", "type first name", "sns.first_name", "{member.first_name}"),
            _s("fill", "type birth date", "sns.birth_date", "{member.birth_date}"),
            _s("fill", "type code", "sns.hcpcs", "{hcpcs}"),
            _s("click", "search", "sns.submit"),
            _s("wait_for", "wait for results", "sns.results"),
            _s(
                "read",
                "read row count",
                "sns.results",
                into=ROW_COUNT,
                read="attribute",
                attribute="data-count",
            ),
        ),
        row_steps=(
            _s("read", "read code", "sns.row_hcpcs", into="row.hcpcs"),
            _s("read", "read date of service", "sns.row_date", into="row.date_of_service"),
            _s("read", "read supplier", "sns.row_supplier", into="row.supplier", optional=True),
        ),
        inputs=(
            "member.mbi",
            "member.first_name",
            "member.last_name",
            "member.birth_date",
            "hcpcs",
        ),
        description=(
            "PLACEHOLDER SELECTORS. Looks up Same or Similar equipment Medicare has paid for, "
            "for one HCPCS code at a time, and reads each result row. Record the real screens "
            "with the client's login before approving."
        ),
        placeholder=True,
    )


TEMPLATES: tuple[AgentTemplate, ...] = (
    AgentTemplate(
        "mycgs_same_or_similar",
        "myCGS Same or Similar",
        "Jurisdictions B and C (CGS).",
        _sns_draft("mycgs", "myCGS Same or Similar", "www.mycgsportal.com", "/sns/inquiry"),
    ),
    AgentTemplate(
        "noridian_same_or_similar",
        "Noridian Same or Similar",
        "Jurisdictions A and D (Noridian).",
        _sns_draft(
            "noridian",
            "Noridian Same or Similar",
            "www.noridianmedicareportal.com",
            "/sns/inquiry",
        ),
    ),
    AgentTemplate(
        "mycgs_medicare_eligibility",
        "Medicare eligibility (myCGS)",
        "Reads Medicare Part B coverage, a Medicare Advantage plan and other insurance.",
        AgentDraft(
            name="Medicare eligibility (myCGS)",
            system="mycgs",
            purpose="eligibility",
            allowed_hosts=("www.mycgsportal.com",),
            start_url="https://www.mycgsportal.com/",
            page_map={
                **_LOGIN_MAP,
                "elig.mbi": "#elig-mbi",
                "elig.last_name": "#elig-last-name",
                "elig.first_name": "#elig-first-name",
                "elig.birth_date": "#elig-dob",
                "elig.submit": "#elig-search",
                "elig.result": "#elig-result",
                "elig.part_b": "#elig-result .part-b",
                "elig.advantage": "#elig-result .advantage-plan",
                "elig.secondary": "#elig-result .secondary-payer",
            },
            sign_in=_sign_in(),
            steps=(
                _s("goto", "open eligibility", value="/eligibility"),
                _s("fill", "type medicare number", "elig.mbi", "{member.mbi}"),
                _s("fill", "type last name", "elig.last_name", "{member.last_name}"),
                _s("fill", "type first name", "elig.first_name", "{member.first_name}"),
                _s("fill", "type birth date", "elig.birth_date", "{member.birth_date}"),
                _s("click", "search", "elig.submit"),
                _s("wait_for", "wait for result", "elig.result"),
                _s("read", "read part b", "elig.part_b", into="coverage.part_b"),
                _s(
                    "read",
                    "read advantage plan",
                    "elig.advantage",
                    into="coverage.advantage_plan",
                    optional=True,
                ),
                _s(
                    "read",
                    "read other insurance",
                    "elig.secondary",
                    into="coverage.secondary_payer",
                    optional=True,
                ),
            ),
            inputs=("member.mbi", "member.first_name", "member.last_name", "member.birth_date"),
            description="PLACEHOLDER SELECTORS. Record the real screens before approving.",
            placeholder=True,
        ),
    ),
    AgentTemplate(
        "parachute_fax_pull",
        "Parachute fax pull",
        "Lists new referrals waiting in Parachute. It reads the list only; files are not "
        "downloaded by the browser worker.",
        AgentDraft(
            name="Parachute fax pull",
            system="parachute",
            purpose="fax_pull",
            allowed_hosts=("dme.parachutehealth.com",),
            start_url="https://dme.parachutehealth.com/",
            page_map={
                **_LOGIN_MAP,
                "inbox.list": "#referrals",
                "inbox.row_id": "#referrals tr.result:nth-child({row.index}) .referral-id",
                "inbox.row_received": "#referrals tr.result:nth-child({row.index}) .received",
                "inbox.row_sender": "#referrals tr.result:nth-child({row.index}) .sender",
            },
            sign_in=_sign_in(),
            steps=(
                _s("goto", "open new referrals", value="/referrals/new"),
                _s("wait_for", "wait for list", "inbox.list"),
                _s(
                    "read",
                    "read row count",
                    "inbox.list",
                    into=ROW_COUNT,
                    read="attribute",
                    attribute="data-count",
                ),
            ),
            row_steps=(
                _s("read", "read referral id", "inbox.row_id", into="row.referral_id"),
                _s("read", "read received", "inbox.row_received", into="row.received_at"),
                _s("read", "read sender", "inbox.row_sender", into="row.sender", optional=True),
            ),
            description="PLACEHOLDER SELECTORS. Record the real screens before approving.",
            placeholder=True,
        ),
    ),
)
TEMPLATE_BY_KEY: dict[str, AgentTemplate] = {t.key: t for t in TEMPLATES}


def agent_json(agent: AgentVersion) -> dict[str, Any]:
    """The definition part of a version, as stored."""
    return {
        "allowed_hosts": list(agent.allowed_hosts),
        "start_url": agent.start_url,
        "page_map": dict(agent.page_map),
        "sign_in": [step_json(s) for s in agent.sign_in],
        "steps": [step_json(s) for s in agent.steps],
        "row_steps": [step_json(s) for s in agent.row_steps],
        "inputs": list(agent.inputs),
        "description": agent.description,
    }
