"""The portal's message templates, as the host registers them with `messaging`: the sign-in
code and the invitation, by text and by email. The code is transactional (the person asked
for it); the invitation is about the patient's own care. No merge field names the patient."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.portal.domain.requests import OWNER

CODE = "sign_in_code"
INVITE = "invite"
_KNOWN = {
    "code": "The one-time code",
    "organization": "Your organization's name",
    "link": "The link to the portal",
    "days": "Days the link works",
}
_CODE_TEXT = "{code} is your {organization} patient portal code. It works for 10 minutes."
_INVITE_TEXT = (
    "{organization} invites you to your patient portal, to see your orders, documents and"
    " bills. Open {link} (works for {days} days). You will be asked for your date of birth."
)


def code_template(channel: str) -> TemplateDef:
    return TemplateDef(
        owner=OWNER,
        key=CODE,
        channel=channel,
        label="Patient portal: sign-in code",
        audience="contact",
        built_in=_CODE_TEXT,
        fields=("code", "organization"),
        known=_KNOWN,
        refusal="The sign-in code may not use {field}",
        owner_name="Patient portal",
        purpose="transactional",
        sample={"code": "123456", "organization": "Sample Medical Supply"},
    )


def invite_template(channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=INVITE,
        channel=channel,
        label="Patient portal: invitation",
        audience="contact",
        built_in=_INVITE_TEXT + (" Reply STOP to opt out." if stop else ""),
        fields=("organization", "link", "days"),
        known=_KNOWN,
        refusal="The invitation may not use {field}",
        owner_name="Patient portal",
        purpose="care",
        needs_stop=stop,
        sample={
            "organization": "Sample Medical Supply",
            "link": "https://example.test/p/portal/invite",
            "days": "7",
        },
    )


TEMPLATES: tuple[TemplateDef, ...] = tuple(
    make(c) for make in (code_template, invite_template) for c in ("text", "email")
)
"""The portal's templates, as the host registers them with `messaging`."""

PRO_CODE = "pro_sign_in_code"
PRO_INVITE = "pro_invite"
_PRO_CODE_TEXT = "{code} is your {organization} portal code. It works for 10 minutes."
_PRO_INVITE_TEXT = (
    "{organization} invites you to its portal for doctors, facilities and labs: paperwork to"
    " sign, orders and documents. Open {link} (works for {days} days). A code will be sent"
    " to you to sign in."
)


def pro_code_template(channel: str) -> TemplateDef:
    return TemplateDef(
        owner=OWNER,
        key=PRO_CODE,
        channel=channel,
        label="Doctor and facility portal: sign-in code",
        audience="professional",
        built_in=_PRO_CODE_TEXT,
        fields=("code", "organization"),
        known=_KNOWN,
        refusal="The sign-in code may not use {field}",
        owner_name="Patient portal",
        purpose="transactional",
        sample={"code": "123456", "organization": "Sample Medical Supply"},
    )


def pro_invite_template(channel: str) -> TemplateDef:
    return TemplateDef(
        owner=OWNER,
        key=PRO_INVITE,
        channel=channel,
        label="Doctor and facility portal: invitation",
        audience="professional",
        built_in=_PRO_INVITE_TEXT,
        fields=("organization", "link", "days"),
        known=_KNOWN,
        refusal="The invitation may not use {field}",
        owner_name="Patient portal",
        purpose="transactional",
        sample={
            "organization": "Sample Medical Supply",
            "link": "https://example.test/p/pro/invite",
            "days": "7",
        },
    )


PRO_TEMPLATES: tuple[TemplateDef, ...] = tuple(
    make(c) for make in (pro_code_template, pro_invite_template) for c in ("text", "email")
)
"""The professionals' portal templates, registered with `messaging` beside `TEMPLATES`."""
