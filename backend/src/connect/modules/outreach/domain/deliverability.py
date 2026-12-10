"""Deliverability: whether a sending domain is set up so mail is trusted, how each mailbox
is doing, when Sam pauses a mailbox's campaigns, and whether a mailbox has room for what
its campaigns will need.

- SPF, DKIM and DMARC are read from DNS TXT records. DKIM is looked for at the selectors
  Google and Microsoft use ("google"; "selector1" and "selector2"). A lookup that could
  not be made is "unknown", never "missing".
- Rates are over a window of days: bounces and complaints per email sent.
- Auto-pause: more than 5 % bounced, or 0.3 % complaints (the Google and Yahoo line), once
  at least 40 emails went in the last 7 days. The thresholds are the organization's own
  settings with these defaults.
- Above Google's bulk-sender level (5,000 emails a day) a missing DMARC record blocks a
  launch; below it every missing record is a warning.
- Domain rotation and warm-up networks are not offered (campaigns plan, section 16).

Pure: no database, no web framework.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from connect.platform.common.errors import ValidationError

# Google's and Yahoo's line for a bulk sender: 5,000 emails a day to their users.
BULK_LEVEL = 5000
DKIM_SELECTORS: dict[str, tuple[str, ...]] = {
    "google": ("google",),
    "microsoft": ("selector1", "selector2"),
}
WINDOWS: tuple[int, ...] = (7, 30)
PAUSE_WINDOW = 7

CheckState = Literal["ok", "missing", "unknown"]


@dataclass(frozen=True, slots=True)
class SendingRules:
    """When Sam pauses a mailbox's campaigns, and how many sends each arm of an
    experiment needs before its result is shown."""

    bounce_rate: float = 0.05
    min_sends: int = 40
    complaint_rate: float = 0.003
    experiment_min_sends: int = 100


def clean_rules(
    *, bounce_rate: float, min_sends: int, complaint_rate: float, experiment_min_sends: int
) -> SendingRules:
    if not 0.005 <= bounce_rate <= 0.5:
        raise ValidationError("the bounce limit must be between 0.5 % and 50 %")
    if not 0.0005 <= complaint_rate <= 0.1:
        raise ValidationError("the complaint limit must be between 0.05 % and 10 %")
    if not 10 <= min_sends <= 10_000:
        raise ValidationError("the minimum number of emails must be between 10 and 10,000")
    if not 20 <= experiment_min_sends <= 100_000:
        raise ValidationError("an experiment needs between 20 and 100,000 emails per version")
    return SendingRules(
        bounce_rate=bounce_rate,
        min_sends=min_sends,
        complaint_rate=complaint_rate,
        experiment_min_sends=experiment_min_sends,
    )


# DNS


@dataclass(frozen=True, slots=True)
class DomainAuth:
    """None: the record could not be looked up just now."""

    spf: bool | None
    dkim: bool | None
    dmarc: bool | None
    # none, quarantine or reject; empty without DMARC.
    dmarc_policy: str = ""


def _joined(records: list[str]) -> list[str]:
    return [" ".join(item.split()).strip().strip('"') for item in records]


def has_spf(records: list[str] | None) -> bool | None:
    if records is None:
        return None
    return any(item.lower().startswith("v=spf1") for item in _joined(records))


def dmarc_policy(records: list[str] | None) -> tuple[bool | None, str]:
    """Whether a DMARC record is published, and its policy."""
    if records is None:
        return None, ""
    for item in _joined(records):
        if item.lower().startswith("v=dmarc1"):
            for part in item.split(";"):
                key, _, value = part.strip().partition("=")
                if key.strip().lower() == "p":
                    return True, value.strip().lower()
            return True, "none"
    return False, ""


def has_dkim(records: list[str] | None) -> bool | None:
    """A DKIM key record: `v=DKIM1` or a non-empty public key `p=`."""
    if records is None:
        return None
    for item in _joined(records):
        lowered = item.lower()
        if "v=dkim1" in lowered:
            return True
        for part in item.split(";"):
            key, _, value = part.strip().partition("=")
            if key.strip().lower() == "p" and value.strip():
                return True
    return False


def any_found(answers: list[bool | None]) -> bool | None:
    """True if any selector has a key; False only when every lookup answered."""
    if any(item is True for item in answers):
        return True
    if any(item is None for item in answers):
        return None
    return False


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    state: CheckState
    # What to do, in plain English. Empty when it is fine.
    fix: str


def domain_checks(auth: DomainAuth, *, domain: str, provider: str) -> tuple[Check, ...]:
    google = provider != "microsoft"
    spf_fix = (
        f'Add a TXT record on {domain}: "v=spf1 include:_spf.google.com ~all".'
        if google
        else f'Add a TXT record on {domain}: "v=spf1 include:spf.protection.outlook.com -all".'
    )
    dkim_fix = (
        "Turn on DKIM in the Google Admin console (Apps, Google Workspace, Gmail, "
        "Authenticate email) and add the TXT record it gives you."
        if google
        else "Turn on DKIM for the domain in the Microsoft 365 Defender portal (Email "
        "authentication settings) and add the two CNAME records it gives you."
    )
    dmarc_fix = (
        f'Add a TXT record at _dmarc.{domain}: "v=DMARC1; p=none; '
        f'rua=mailto:dmarc@{domain}". Start with p=none and tighten it later.'
    )

    def one(name: str, value: bool | None, fix: str) -> Check:
        if value is None:
            return Check(name, "unknown", "Sam could not look this up just now. It tries again.")
        return Check(name, "ok" if value else "missing", "" if value else fix)

    return (
        one("SPF", auth.spf, spf_fix),
        one("DKIM", auth.dkim, dkim_fix),
        one("DMARC", auth.dmarc, dmarc_fix),
    )


def domain_gate(
    auth: DomainAuth | None, *, domain: str, daily_total: int
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Warnings and blocking gaps for a launch. Only a missing DMARC record above Google's
    bulk level blocks; everything else is a warning."""
    if auth is None or not domain:
        return (), ()
    missing = [
        name
        for name, value in (("SPF", auth.spf), ("DKIM", auth.dkim), ("DMARC", auth.dmarc))
        if value is False
    ]
    if not missing:
        return (), ()
    if auth.dmarc is False and daily_total > BULK_LEVEL:
        return (), (
            f"{domain} has no DMARC record. Above {BULK_LEVEL:,} emails a day Google and "
            "Yahoo refuse mail without one. Add it, then launch (see Deliverability).",
        )
    return (
        f"{domain} is missing {', '.join(missing)}. Email may land in spam; see "
        "Deliverability on the Mailboxes tab for the fix.",
    ), ()


# Rates and auto-pause


@dataclass(frozen=True, slots=True)
class Rates:
    sends: int
    bounces: int
    complaints: int
    unsubscribes: int

    @staticmethod
    def _share(part: int, whole: int) -> float | None:
        return round(part / whole, 4) if whole else None

    @property
    def bounce_rate(self) -> float | None:
        return self._share(self.bounces, self.sends)

    @property
    def complaint_rate(self) -> float | None:
        return self._share(self.complaints, self.sends)

    @property
    def unsubscribe_rate(self) -> float | None:
        return self._share(self.unsubscribes, self.sends)


def _percent(value: float) -> str:
    text = f"{value * 100:.2f}".rstrip("0").rstrip(".")
    return f"{text} %"


def pause_reason(rates: Rates, rules: SendingRules) -> str:
    """Why this mailbox's campaigns must pause now, or empty. Nothing is decided on fewer
    than `rules.min_sends` emails."""
    if rates.sends < rules.min_sends:
        return ""
    if rates.bounces / rates.sends > rules.bounce_rate:
        return (
            f"{rates.bounces} of the last {rates.sends} emails bounced "
            f"({_percent(rates.bounces / rates.sends)}, the limit is "
            f"{_percent(rules.bounce_rate)})."
        )
    if rates.complaints / rates.sends >= rules.complaint_rate:
        return (
            f"{rates.complaints} of the last {rates.sends} emails drew a complaint "
            f"({_percent(rates.complaints / rates.sends)}, the limit is "
            f"{_percent(rules.complaint_rate)})."
        )
    return ""


PAUSE_FIX = (
    "Sam paused the campaigns sending from this mailbox to protect it. To fix it: remove "
    "or check the addresses that bounced, raise the lowest address certainty a campaign "
    "accepts, make sure SPF, DKIM and DMARC are set up, and send fewer emails a day for a "
    "while. Then choose Clear the pause and resume each campaign."
)


@dataclass(frozen=True, slots=True)
class Health:
    paused_at: datetime | None
    reason: str
    cleared_at: datetime | None = None

    @property
    def paused(self) -> bool:
        return self.paused_at is not None and (
            self.cleared_at is None or self.cleared_at < self.paused_at
        )


# Capacity


@dataclass(frozen=True, slots=True)
class Forecast:
    days: int
    daily_cap: int
    # Emails needed each day, in date order.
    needed: tuple[tuple[date, int], ...]
    over_days: int
    peak: int
    peak_day: date | None
    warning: str


def forecast(needed: dict[date, int], *, daily_cap: int, label: str, days: int) -> Forecast:
    ordered = tuple(sorted(needed.items()))
    over = [(day, count) for day, count in ordered if count > daily_cap]
    peak_day, peak = max(
        ordered, key=lambda item: (item[1], -item[0].toordinal()), default=(None, 0)
    )
    warning = ""
    if over:
        worst_day, worst = max(over, key=lambda item: (item[1], -item[0].toordinal()))
        warning = (
            f"On {len(over)} of the next {days} days the campaigns on {label} need more than "
            f"its limit of {daily_cap} a day (the most: {worst} on "
            f"{worst_day.strftime('%a %d %b')}). Those emails wait for the next day. Lower a "
            "campaign's emails a day, raise this mailbox's limit, or move a campaign to "
            "another mailbox."
        )
    return Forecast(
        days=days,
        daily_cap=daily_cap,
        needed=ordered,
        over_days=len(over),
        peak=peak,
        peak_day=peak_day,
        warning=warning,
    )
