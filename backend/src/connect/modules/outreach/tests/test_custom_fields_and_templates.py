"""Tests for custom-field merge tags and phone-only/email-less lead safety in outreach."""

from __future__ import annotations

from uuid import uuid4

import pytest

from connect.modules.outreach.domain.agent import Settings as SamSettings
from connect.modules.outreach.domain.lead import Lead, clean_lead
from connect.modules.outreach.domain.template import clean_template, render
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow


def _sam_settings() -> SamSettings:
    return SamSettings(
        agent_name="Sam",
        business_name="Connect Care",
        from_name="Sam from Connect Care",
        reply_to="sam@connectcare.example",
        mailing_address="100 Main St, Austin TX",
        time_zone="America/Chicago",
        mode="manual",
        test_mode=True,
        test_address="test@connectcare.example",
        follow_up_gap_days=3,
        max_touches=3,
        daily_cap=25,
        window_start="09:00",
        window_end="17:00",
    )


def test_custom_field_merge_tags_clean_and_render() -> None:
    tmpl = clean_template(
        subject="Hello {{firstName|there}} from {{custom.territory|your region}}",
        body="We noticed your clinic uses {{custom.ehr_system}} for scheduling.",
    )
    lead = Lead(
        id=uuid4(),
        tenant_id=uuid4(),
        email="doc@clinic.example",
        first_name="Elena",
        last_name="Rios",
        company="Valley Health",
        status="active",
        source="file",
        created_at=utcnow(),
        custom_fields={"ehr_system": "Athenahealth"},
    )
    rendered = render(tmpl, lead=lead, settings=_sam_settings())
    assert rendered.subject == "Hello Elena from your region"
    assert "Athenahealth" in rendered.body
    assert rendered.missing == ()

    with pytest.raises(ValidationError, match="unknown merge field"):
        clean_template(subject="Hi", body="Bad {{unknown_tag.foo}}")


def test_clean_lead_supports_blank_email_when_explicit_for_phone_only_updates() -> None:
    details = clean_lead(
        email="",
        first_name="Nina",
        last_name="Patel",
        company="Westside PT",
        phone="+14155550199",
        custom_fields={"Referral Tier": "Priority A"},
        allow_blank_email=True,
    )
    assert details.email == ""
    assert details.custom_fields == {"referral_tier": "Priority A"}

    with pytest.raises(ValidationError, match="valid email"):
        clean_lead(email="", first_name="Nina", last_name="Patel", company="Westside PT")
