"""Where a client's faxes and outside orders come from: the fax route and Parachute.

- The fax route: the Microsoft 365 mailbox (as before), eFax or Faxage. The route a client
  picks is used both ways: received faxes are read from it, and doctor requests and payer
  packets leave through it. A vendor route needs the vendor's account in the secret store,
  kept by our staff; without one the step becomes a "Needs you" item.
- Parachute Health: orders pulled from Parachute arrive like a fax, with source
  "Parachute" and Parachute's order reference kept so the same order is never taken twice.

Both are off by default. Business data only: no patient detail is kept here.

The websites a client signs in to (owner decision of 1 December 2026): Parachute, Bonafide,
myCGS and Noridian each have a switch per client, off for a new client. While a website is
off its robots never run from an order and nothing asks for its login. Parachute's switch
is `parachute_on`. A client from before the switches has none chosen (None) for the other
three: it counts as on when the client already had that website working (a kept login or
an approved robot), so nothing that worked stops, and is settled at the next pass. The
logins are in the secret store; here only who changed one and when, and the last sign-in
test's outcome.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

FaxRoute = Literal["mailbox", "efax", "faxage"]
FAX_ROUTES: tuple[FaxRoute, ...] = get_args(FaxRoute)
FAX_ROUTE_LABEL: dict[FaxRoute, str] = {
    "mailbox": "Microsoft 365 mailbox",
    "efax": "eFax",
    "faxage": "Faxage",
}
VENDOR_ROUTES: frozenset[FaxRoute] = frozenset({"efax", "faxage"})

PARACHUTE = "Parachute"
PARACHUTE_KEY = "parachute:"
"""A seen key `parachute:<reference>`: this Parachute order was taken."""
MAX_PROBLEM = 300


def fax_route_of(value: str) -> FaxRoute:
    for route in FAX_ROUTES:
        if route == value:
            return route
    raise ValidationError("the fax route is the mailbox, eFax or Faxage")


SignInOutcome = Literal["signed_in", "wrong_login", "code_refused", "no_load", "unknown"]
SIGN_IN_OUTCOMES: tuple[SignInOutcome, ...] = get_args(SignInOutcome)


@dataclass(frozen=True, slots=True)
class SiteLog:
    """Who last changed a website's login and when, and its last sign-in test. Never the
    login itself."""

    login_changed_at: datetime | None = None
    login_changed_by: UUID | None = None
    test_at: datetime | None = None
    test_by: UUID | None = None
    test_outcome: SignInOutcome | None = None
    test_run_id: UUID | None = None
    """The browser agent run of the test, when it went through an agent (its pictures)."""
    test_pictures: int = 0
    permission_confirmed_at: datetime | None = None
    permission_confirmed_by: UUID | None = None
    """Who last confirmed, when switching the website on, that the client has the
    website's written permission (or a contract) that allows a robot (`SITE_RULES`)."""


@dataclass(frozen=True, slots=True)
class Connections:
    tenant_id: UUID
    fax_route: FaxRoute = "mailbox"
    fax_started_at: datetime | None = None
    """When a vendor route was chosen. Only faxes received after it are collected."""
    parachute_on: bool = False
    parachute_cursor: str = ""
    """Where the next pull from Parachute starts (the feed's own cursor)."""
    last_pull_at: datetime | None = None
    last_pull_taken: int = 0
    last_pull_waiting: int = 0
    """Orders seen in Parachute that came without a document: not taken yet."""
    last_problem: str = ""
    """The last pull's problem in plain words, without patient detail. Empty when it
    went."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    bonafide_on: bool | None = None
    mycgs_on: bool | None = None
    noridian_on: bool | None = None
    """None: never chosen (see `site_on`)."""
    site_logs: Mapping[str, SiteLog] = field(default_factory=dict[str, SiteLog])
    """By website key: who last changed its login and its last sign-in test."""

    @property
    def vendor(self) -> bool:
        return self.fax_route in VENDOR_ROUTES


def changed_connections(
    old: Connections,
    *,
    fax_route: FaxRoute,
    parachute_on: bool,
    fax_gateway: str,
    by: UUID,
    now: datetime,
) -> Connections:
    """A person's change. A vendor route takes faxes from now on; a client who still sends
    by email to a fax service must clear that first, so a request is never sent two ways."""
    if fax_route in VENDOR_ROUTES and fax_gateway.strip():
        raise ValidationError(
            f"Clear the fax service ending in Settings first: with "
            f"{FAX_ROUTE_LABEL[fax_route]} chosen, faxes leave through "
            f"{FAX_ROUTE_LABEL[fax_route]}."
        )
    started = old.fax_started_at
    if fax_route != old.fax_route:
        started = now if fax_route in VENDOR_ROUTES else None
    return replace(
        old,
        fax_route=fax_route,
        fax_started_at=started,
        parachute_on=parachute_on,
        updated_at=now,
        updated_by=by,
    )


def after_pull(
    old: Connections,
    *,
    cursor: str,
    taken: int,
    waiting: int,
    problem: str,
    now: datetime,
) -> Connections:
    return replace(
        old,
        parachute_cursor=cursor if not problem else old.parachute_cursor,
        last_pull_at=now,
        last_pull_taken=taken,
        last_pull_waiting=waiting,
        last_problem=" ".join(problem.split())[:MAX_PROBLEM],
    )


# ---- the websites a client signs in to: switched on or off, and their logins -------------

Site = Literal["parachute", "bonafide", "mycgs", "noridian"]
SITES: tuple[Site, ...] = get_args(Site)
SITE_LABEL: dict[Site, str] = {
    "parachute": "Parachute Health",
    "bonafide": "Bonafide",
    "mycgs": "myCGS (Medicare, CGS)",
    "noridian": "Noridian Medicare Portal",
}
SHORT_NAME: dict[Site, str] = {
    "parachute": "Parachute",
    "bonafide": "Bonafide",
    "mycgs": "myCGS",
    "noridian": "Noridian",
}
SITE_USE: dict[Site, str] = {
    "parachute": "Pulls the new orders your referral sources send through Parachute Health.",
    "bonafide": "Writes each finished order into Bonafide, your order system.",
    "mycgs": "Checks Medicare eligibility and Same or Similar for patients in CGS states.",
    "noridian": "Checks Medicare eligibility and Same or Similar for patients in Noridian states.",
}
SITE_OFF: dict[Site, str] = {
    "parachute": "No orders are pulled from Parachute.",
    "bonafide": "Intake does not write orders into Bonafide; a person on your team enters them.",
    "mycgs": (
        "The robots for myCGS do not run; the Medicare check or the Same or Similar check "
        "goes to a person, who can record the result by hand."
    ),
    "noridian": (
        "The robots for Noridian do not run; the Medicare check or the Same or Similar check "
        "goes to a person, who can record the result by hand."
    ),
}
SITE_RULES: dict[Site, str] = {
    "parachute": (
        "Parachute's terms forbid scraping without its written permission. Use Parachute's "
        "Bonafide integration instead, or switch on only with Parachute's written permission."
    ),
    "bonafide": (
        "Check that your WellSky contract allows a dedicated robot user before switching on."
    ),
    "mycgs": (
        "myCGS's rules forbid bots and shared logins. Switch on only with written permission "
        "from CGS. Staff can check Same or Similar by hand and record it on the order."
    ),
    "noridian": (
        "Noridian allows one person per login and no sharing. Switch on only with written "
        "permission from Noridian. Staff can check by hand and record it on the order."
    ),
}
"""Why the website's own rules stand in the way of a robot, in plain words (owner decision
of 1 December 2026, `AIDocs/04-Modules/intake/portal-terms-review.md`). Switching such a
website on needs a person to confirm `PERMISSION_CONFIRM`."""
ROBOTS_FORBIDDEN: frozenset[Site] = frozenset({"parachute", "mycgs", "noridian"})
"""The websites whose own terms forbid robots. A process block that runs a robot there
never runs by itself: a person presses Run (owner rule: never automate a login a
website's terms forbid)."""
PERMISSION_CONFIRM = "I have written permission (or a contract) that allows this."
PERMISSION_NEEDED = "Confirm that you have written permission (or a contract) that allows this."
MAX_LOGIN_TEXT = 200
TEST_EVERY = timedelta(minutes=1)
"""A sign-in test runs at most once a minute for each website of a client."""

SIGN_IN_WORDS: dict[SignInOutcome, str] = {
    "signed_in": "Signed in",
    "wrong_login": "Wrong username or password",
    "code_refused": "Sign-in code was refused (check the authenticator key)",
    "no_load": "The website did not load",
    "unknown": "Could not tell \N{EM DASH} check the website",
}
_BASE32 = re.compile(r"^[A-Z2-7]+$")


def site_of(value: str) -> Site:
    for site in SITES:
        if site == value:
            return site
    raise ValidationError("the website is Parachute, Bonafide, myCGS or Noridian")


def site_or_none(value: str) -> Site | None:
    for site in SITES:
        if site == value:
            return site
    return None


def outcome_of(value: str) -> SignInOutcome | None:
    for outcome in SIGN_IN_OUTCOMES:
        if outcome == value:
            return outcome
    return None


def switched_off(site: Site) -> str:
    """Why a robot for the website did not run, in words for a "Needs you" item."""
    return f"{SHORT_NAME[site]} is switched off in Connections."


def site_choice(connections: Connections, site: Site) -> bool | None:
    """The client's own choice for the website, or None when it was never made (a client
    from before the switches)."""
    if site == "parachute":
        return connections.parachute_on
    if site == "bonafide":
        return connections.bonafide_on
    if site == "mycgs":
        return connections.mycgs_on
    return connections.noridian_on


def site_on(connections: Connections, site: Site, *, had: bool) -> bool:
    """Whether the website is switched on. Never chosen: on only when the client already
    had it working (a kept login or an approved robot for it), so nothing stops."""
    choice = site_choice(connections, site)
    return had if choice is None else choice


def undecided(connections: Connections) -> bool:
    return any(site_choice(connections, site) is None for site in SITES)


def settled(connections: Connections, had: Mapping[Site, bool]) -> Connections:
    """Every switch decided: one never chosen takes `site_on`'s answer."""
    return replace(
        connections,
        bonafide_on=site_on(connections, "bonafide", had=had.get("bonafide", False)),
        mycgs_on=site_on(connections, "mycgs", had=had.get("mycgs", False)),
        noridian_on=site_on(connections, "noridian", had=had.get("noridian", False)),
    )


def switched(
    connections: Connections, site: Site, on: bool, *, by: UUID, now: datetime
) -> Connections:
    if site == "parachute":
        changed = replace(connections, parachute_on=on)
    elif site == "bonafide":
        changed = replace(connections, bonafide_on=on)
    elif site == "mycgs":
        changed = replace(connections, mycgs_on=on)
    else:
        changed = replace(connections, noridian_on=on)
    return replace(changed, updated_at=now, updated_by=by)


def site_log(connections: Connections, site: Site) -> SiteLog:
    return connections.site_logs.get(site, SiteLog())


def _with_log(connections: Connections, site: Site, log: SiteLog) -> Connections:
    return replace(connections, site_logs={**connections.site_logs, site: log})


def permission_confirmed(
    connections: Connections, site: Site, *, by: UUID, now: datetime
) -> Connections:
    """A person confirmed the website's written permission (or a contract) on switching it
    on."""
    log = replace(
        site_log(connections, site), permission_confirmed_at=now, permission_confirmed_by=by
    )
    return _with_log(connections, site, log)


def login_changed(connections: Connections, site: Site, *, by: UUID, now: datetime) -> Connections:
    log = replace(site_log(connections, site), login_changed_at=now, login_changed_by=by)
    return _with_log(connections, site, log)


def with_sign_in_test(
    connections: Connections,
    site: Site,
    *,
    outcome: SignInOutcome,
    by: UUID,
    now: datetime,
    run_id: UUID | None = None,
    pictures: int = 0,
) -> Connections:
    log = replace(
        site_log(connections, site),
        test_at=now,
        test_by=by,
        test_outcome=outcome,
        test_run_id=run_id,
        test_pictures=pictures,
    )
    return _with_log(connections, site, log)


def check_test_wait(connections: Connections, site: Site, now: datetime) -> None:
    """A sign-in test at most once a minute for each website."""
    last = site_log(connections, site).test_at
    if last is not None and now - last < TEST_EVERY:
        left = max(1, int((TEST_EVERY - (now - last)).total_seconds()))
        raise ConflictError(
            f"A sign-in test for {SHORT_NAME[site]} ran less than a minute ago. "
            f"Try again in {left} second{'s' if left != 1 else ''}."
        )


def mask_username(username: str) -> str:
    """The first two characters, then dots: enough to recognise, not to reuse."""
    kept = username.strip()
    return f"{kept[:2]}\N{BULLET}\N{BULLET}\N{BULLET}" if kept else ""


def clean_totp_secret(value: str) -> str:
    """An authenticator setup key as base32 without spaces, dashes or padding. Empty: the
    website asks for no sign-in code."""
    text = "".join(value.split()).replace("-", "").upper().rstrip("=")
    if not text:
        return ""
    if not _BASE32.match(text) or not 16 <= len(text) <= 128:
        raise ValidationError(
            "The authenticator setup key is letters A to Z and digits 2 to 7, as the website "
            "shows it. Leave it empty if the website asks for no sign-in code."
        )
    try:
        base64.b32decode(text + "=" * (-len(text) % 8))
    except ValueError, binascii.Error:
        raise ValidationError("The authenticator setup key could not be read.") from None
    return text


def check_login(username: str, password: str, totp_secret: str = "") -> tuple[str, str, str]:
    """The login as kept: the username trimmed, the password as typed, the key cleaned."""
    name = username.strip()
    if not 1 <= len(name) <= MAX_LOGIN_TEXT:
        raise ValidationError("The username is 1 to 200 characters.")
    if not password.strip() or len(password) > MAX_LOGIN_TEXT:
        raise ValidationError("The password is 1 to 200 characters.")
    return name, password, clean_totp_secret(totp_secret)


def sign_in_outcome(
    *, done: bool, failure: str, failed_kind: str, code_done: bool, problem: str
) -> SignInOutcome:
    """What a sign-in test found, from what the browser worker did.

    - Every sign-in step went through: signed in.
    - The first page did not open (a `goto` step failed): the website did not load.
    - The worker could not make a code from the key, or the sign-in was refused after the
      code was typed: the code was refused.
    - Any other refused sign-in (at the password, or the code field never came because the
      password was refused): wrong username or password.
    - Anything else: could not tell.
    """
    if done:
        return "signed_in"
    if failed_kind == "goto":
        return "no_load"
    if "sign-in code secret" in problem:
        return "code_refused"
    if failure == "not_connected":
        return "code_refused" if code_done and failed_kind != "totp" else "wrong_login"
    return "unknown"


def robots_forbidden(system: str, *, permitted: bool = False) -> str:
    """Why a robot on this website may not run by itself, in a few words. Empty when the
    website's terms do not forbid robots, or when the client confirmed the website's written
    permission (Connections, Logins): then the usual levels apply."""
    site = site_or_none(system)
    if site is None or site not in ROBOTS_FORBIDDEN or permitted:
        return ""
    return f"{SHORT_NAME[site]}'s terms forbid robots without written permission"


def needs_written_permission(system: str) -> bool:
    """Whether a robot runs by itself on this website only with its written permission."""
    site = site_or_none(system)
    return site is not None and site in ROBOTS_FORBIDDEN
