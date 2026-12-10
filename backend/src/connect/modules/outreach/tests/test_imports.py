# pyright: reportPrivateUsage=false
"""Living lists (campaigns Phase 3), in memory: import batches and where details came from,
the re-import comparison and its rules (never restart, never revive, never delete, never a
first email twice), organizations and "may have moved", saved column mappings, the address
check before a first email, and do-not-contact for a whole organization or domain.

Every person and address here is made up (`*.example.org`)."""

import csv
import io
import struct
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.outreach.application.campaigns import StepInput
from connect.modules.outreach.application.orgs import MailDomains
from connect.modules.outreach.domain.campaign import Campaign
from connect.modules.outreach.domain.imports import ImportBatch, header_signature
from connect.modules.outreach.domain.lead import Lead, clean_lead
from connect.modules.outreach.domain.orgs import name_key, org_key, person_key
from connect.modules.outreach.infrastructure.dns import DnsDomainCheck, parse_mx
from connect.modules.outreach.tests.fakes import (
    OWNER,
    TENANT,
    FakeDomainCheck,
    World,
)
from connect.modules.outreach.tests.test_campaigns import MONDAY, _approve_all, _passes, _world
from connect.platform.common.errors import ConflictError

HEADERS = ["Name", "Email", "Title", "Organization", "How sure", "Notes", "Phone"]

FIRST_FILE = [
    [
        "Avery Abbot",
        "avery@hospital-a.example.org",
        "DME Director",
        "Hospital A",
        "verified",
        "",
        "",
    ],
    ["Blake Hollis", "blake@hospital-b.example.org", "CFO", "Hospital B", "verified", "", ""],
    ["Casey Oakes", "casey@hospital-c.example.org", "VP Ops", "Hospital C", "verified", "", ""],
    ["Drew Vance", "drew@hospital-d.example.org", "Director", "Hospital D", "verified", "", ""],
    ["Emery Foster", "emery@hospital-e.example.org", "Manager", "Hospital E", "verified", "", ""],
    [
        "Finley Mercer",
        "finley@hospital-f.example.org",
        "Director",
        "Hospital F",
        "best guess",
        "",
        "",
    ],
    [
        "Gray Tate",
        "gray@hospital-g.example.org",
        "CFO",
        "Hospital G",
        "verified",
        "verify before sending",
        "",
    ],
]

# The revised file: Avery's title changed, Blake has a phone, Casey is gone, Drew (who
# unsubscribed) is listed again, Emery (mid-sequence) has a new address, Finley's address
# is now verified, Gray's note to check first is gone, and Harper is new.
REVISED_FILE = [
    ["Avery Abbot", "avery@hospital-a.example.org", "VP DME", "Hospital A", "verified", "", ""],
    [
        "Blake Hollis",
        "blake@hospital-b.example.org",
        "CFO",
        "Hospital B",
        "verified",
        "",
        "555-0100",
    ],
    ["Drew Vance", "drew@hospital-d.example.org", "Director", "Hospital D", "verified", "", ""],
    [
        "Emery Foster",
        "emery.foster@hospital-e-health.example.org",
        "Manager",
        "Hospital E",
        "verified",
        "",
        "",
    ],
    [
        "Finley Mercer",
        "finley@hospital-f.example.org",
        "Director",
        "Hospital F",
        "email verified",
        "",
        "",
    ],
    ["Gray Tate", "gray@hospital-g.example.org", "CFO", "Hospital G", "verified", "", ""],
    ["Harper Dalton", "harper@hospital-h.example.org", "COO", "Hospital H", "verified", "", ""],
]


def _csv(rows: list[list[str]], headers: list[str] | None = None) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers or HEADERS)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _lead(world: World, email: str) -> Lead:
    return next(lead for lead in world.leads.rows.values() if lead.email == email)


def _by_key(batch: ImportBatch) -> dict[str, str]:
    """Each row's group, by the address shown."""
    return {item.email: item.kind for item in batch.diff}


async def _campaign(world: World) -> Campaign:
    desk = world.campaigns
    campaign = await desk.create(TENANT, name="Hospitals", purpose="sales", by=OWNER.user_id)
    return await desk.set_steps(
        TENANT,
        campaign.id,
        [
            StepInput(subject="A question, {{firstName}}", body="Hi {{firstName}},\n\nA note."),
            StepInput(delay=3, subject="Following up", body="Hi {{firstName}},\n\nAgain."),
        ],
        by=OWNER.user_id,
    )


async def _first_import(world: World, campaign: Campaign) -> ImportBatch:
    batch = await world.imports.preview(
        TENANT,
        filename="weekly.csv",
        data=_csv(FIRST_FILE),
        by=OWNER.user_id,
        source_name="Weekly list",
        campaign_id=campaign.id,
    )
    assert batch.counts["new"] == 7
    return await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])


async def _running(world: World) -> Campaign:
    """Seven people imported into a campaign; five start on Monday, two are held."""
    campaign = await _campaign(world)
    await _first_import(world, campaign)
    counts = await world.campaign_rows.counts(TENANT, campaign.id)
    assert counts.by_state == {"eligible": 5, "held": 2}
    await _approve_all(world, campaign.id)
    await world.campaigns.launch(TENANT, campaign.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)
    return campaign


def _first_emails(world: World) -> dict[UUID, int]:
    found: dict[UUID, int] = {}
    for send in world.sends.rows.values():
        if send.step == 1 and not send.is_test and send.status != "failed":
            assert send.lead_id is not None
            found[send.lead_id] = found.get(send.lead_id, 0) + 1
    return found


# The acceptance case: a revised file


async def test_a_revised_file_never_restarts_revives_deletes_or_duplicates_anyone() -> None:
    world = await _world()
    campaign = await _running(world)
    emery = _lead(world, "emery@hospital-e.example.org")
    drew = _lead(world, "drew@hospital-d.example.org")
    assert set(_first_emails(world)) == {
        _lead(world, f"{name}@hospital-{letter}.example.org").id
        for name, letter in (("avery", "a"), ("blake", "b"), ("casey", "c"), ("drew", "d"))
    } | {emery.id}
    await world.leads.set_status(TENANT, drew.id, "unsubscribed", now=world.now)
    before = {item.lead_id: item for item in world.campaign_rows.enrolment_rows.values()}
    leads_before = len(world.leads.rows)

    world.advance(days=1)
    batch = await world.imports.preview(
        TENANT,
        filename="weekly (revised).csv",
        data=_csv(REVISED_FILE),
        by=OWNER.user_id,
        source_name="Weekly list",
    )
    # The saved mapping of this source was used, and the comparison is right.
    assert batch.profile_id is not None and batch.structure_note == ""
    groups = _by_key(batch)
    assert groups["avery@hospital-a.example.org"] == "conflict"
    assert groups["blake@hospital-b.example.org"] == "changed"
    assert groups["casey@hospital-c.example.org"] == "missing"
    assert groups["drew@hospital-d.example.org"] == "stopped"
    assert groups["emery@hospital-e.example.org"] == "conflict"
    assert groups["finley@hospital-f.example.org"] == "now_eligible"
    assert groups["gray@hospital-g.example.org"] == "now_eligible"
    assert groups["harper@hospital-h.example.org"] == "new"
    counts = {kind: batch.counts[kind] for kind in ("new", "changed", "now_eligible")}
    assert counts == {"new": 1, "changed": 1, "now_eligible": 2}
    assert (batch.counts["conflict"], batch.counts["stopped"], batch.counts["missing"]) == (2, 1, 1)
    items = {item.email: item for item in batch.diff}
    assert "new address" in items["emery@hospital-e.example.org"].reason
    assert not items["emery@hospital-e.example.org"].can_apply
    assert "Unsubscribed" in items["drew@hospital-d.example.org"].reason
    assert not items["casey@hospital-c.example.org"].can_apply
    assert 'Job title is "VP DME"' in items["avery@hospital-a.example.org"].reason
    # Previewing changed nothing.
    assert len(world.leads.rows) == leads_before
    assert _lead(world, "avery@hospital-a.example.org").title == "DME Director"

    # Accept every group, and try to force the rows that may not be applied.
    applied = await world.imports.apply(
        TENANT,
        batch.id,
        by=OWNER.user_id,
        groups=["new", "changed", "now_eligible", "conflict", "stopped", "missing"],
        keys=[item.key for item in batch.diff],
    )
    assert applied.state == "applied"
    assert applied.counts["applied_new"] == 1 and applied.counts["applied_conflict"] == 1

    # One new person; nobody deleted; nobody twice.
    assert len(world.leads.rows) == leads_before + 1
    emails = [lead.email for lead in world.leads.rows.values()]
    assert len(emails) == len(set(emails))
    assert "emery.foster@hospital-e-health.example.org" not in emails
    # Emery keeps the address Sam started with, and their place in the sequence.
    assert _lead(world, "emery@hospital-e.example.org").id == emery.id
    after = {item.lead_id: item for item in world.campaign_rows.enrolment_rows.values()}
    assert after[emery.id].state == "in_sequence" and after[emery.id].current_step == 1
    assert after[emery.id].next_due == before[emery.id].next_due
    # Avery's new title was accepted; their sequence is untouched.
    avery = _lead(world, "avery@hospital-a.example.org")
    assert avery.title == "VP DME"
    assert after[avery.id].state == "in_sequence" and after[avery.id].current_step == 1
    assert _lead(world, "blake@hospital-b.example.org").phone == "555-0100"
    # Drew stays unsubscribed; Casey is still there.
    assert _lead(world, "drew@hospital-d.example.org").status == "unsubscribed"
    casey = _lead(world, "casey@hospital-c.example.org")
    assert after[casey.id] == before[casey.id]
    # The two held people are released for the rules to look at again.
    finley = _lead(world, "finley@hospital-f.example.org")
    gray = _lead(world, "gray@hospital-g.example.org")
    assert finley.certainty == "verified" and gray.notes == ""
    assert after[finley.id].state == "eligible" and after[gray.id].state == "eligible"
    # Harper is a lead, not added to a running campaign.
    harper = _lead(world, "harper@hospital-h.example.org")
    assert harper.id not in after

    # Two more weeks of sending: nobody gets a first email twice, nothing goes to the new
    # address, and nothing more goes to Drew.
    world.advance(days=1)
    sent_before = {send.id for send in world.sends.rows.values()}
    await _passes(world, 14)
    assert all(count == 1 for count in _first_emails(world).values())
    later = [send for send in world.sends.rows.values() if send.id not in sent_before]
    assert all(send.to_address != "emery.foster@hospital-e-health.example.org" for send in later)
    assert all(send.lead_id != drew.id for send in later)
    assert world.campaign_rows.enrolment_rows[after[drew.id].id].state == "stopped"

    # An import is applied once.
    with pytest.raises(ConflictError):
        await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])
    # Audit entries for both steps, with counts and no lead details.
    actions = world.audit.actions()
    assert actions.count("outreach.imports.preview") == 2
    assert actions.count("outreach.imports.apply") == 2
    details = " ".join(
        str(entry.detail) for entry in world.audit.entries if "imports" in entry.action
    )
    assert "@" not in details and "Hospital" not in details and "weekly" not in details
    assert campaign.id in world.campaign_rows.rows


async def test_the_same_person_in_two_files_with_different_titles_is_one_person() -> None:
    world = await _world()
    # The first file comes in through the Leads tab, as it always has.
    first = await world.desk.import_file(
        TENANT,
        filename="list one.csv",
        data=_csv([FIRST_FILE[0]]),
        mapping=None,
        fill_gaps=True,
        by=OWNER.user_id,
    )
    assert first.added == 1
    # ...and is kept as a batch, with where each detail came from.
    batches = await world.imports.batches(TENANT, limit=10, offset=0)
    assert [(item.origin, item.state, item.counts["added"]) for item in batches] == [
        ("leads", "applied", 1)
    ]
    avery = _lead(world, "avery@hospital-a.example.org")
    sources = {item.field: item for item in await world.imports.sources(TENANT, avery.id)}
    assert sources["title"].source_value == "DME Director"
    assert sources["company"].normalised_value == "Hospital A"
    assert avery.org_id is not None

    second = [
        ["Avery Abbot", "avery@hospital-a.example.org", "Chief Operating Officer", "Hospital A"]
    ]
    batch = await world.imports.preview(
        TENANT,
        filename="list two.csv",
        data=_csv(second, HEADERS[:4]),
        by=OWNER.user_id,
    )
    [item] = batch.diff
    assert item.kind == "conflict" and item.lead_id == avery.id
    assert [(change.field, change.before, change.after) for change in item.changes] == [
        ("title", "DME Director", "Chief Operating Officer")
    ]
    await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=[], keys=[item.key])
    assert len(world.leads.rows) == 1
    assert _lead(world, "avery@hospital-a.example.org").title == "Chief Operating Officer"
    # Both files are now sources of the title.
    titles = [
        item.source_value
        for item in await world.imports.sources(TENANT, avery.id)
        if item.field == "title"
    ]
    assert titles == ["DME Director", "Chief Operating Officer"]


async def test_a_saved_mapping_is_used_for_the_next_file_from_the_source() -> None:
    world = await _world()
    headers = ["Contact", "Inbox", "Their job", "Where they work"]
    rows = [["Pat Lee", "pat@clinic-one.example.org", "Office Manager", "Clinic One"]]
    first = await world.imports.preview(
        TENANT,
        filename="acme-1.csv",
        data=_csv(rows, headers),
        by=OWNER.user_id,
        source_name="Acme Data",
    )
    # Sam cannot tell what "Their job" and "Where they work" hold, so the person says.
    assert first.mapping[2] == "" and first.mapping[3] == ""
    mapping = ["full_name", "email", "title", "company"]
    chosen = await world.imports.preview(
        TENANT,
        filename="acme-1.csv",
        data=_csv(rows, headers),
        by=OWNER.user_id,
        source_name="Acme Data",
        mapping=mapping,
    )
    await world.imports.apply(TENANT, chosen.id, by=OWNER.user_id, groups=["new"], keys=[])
    [profile] = await world.imports.profiles(TENANT)
    assert profile.name == "Acme Data" and list(profile.mapping) == mapping
    assert profile.signature == header_signature(tuple(headers))

    # The next file from Acme: the saved mapping, without asking.
    more = [["Sam Roe", "sam@clinic-two.example.org", "Practice Owner", "Clinic Two"]]
    second = await world.imports.preview(
        TENANT,
        filename="acme-2.csv",
        data=_csv(more, headers),
        by=OWNER.user_id,
        source_name="Acme Data",
    )
    assert list(second.mapping) == mapping and second.profile_id == profile.id
    assert second.structure_note == ""
    item, gone = second.diff
    assert item.kind == "new" and item.values["title"] == "Practice Owner"
    # Pat was in the last file from Acme: shown as missing, never deleted.
    assert (gone.kind, gone.email) == ("missing", "pat@clinic-one.example.org")
    assert item.org == "Clinic Two"

    # A file whose columns changed is flagged; the columns Sam knew keep their meaning.
    changed = await world.imports.preview(
        TENANT,
        filename="acme-3.csv",
        data=_csv([[*more[0], "555-0101"]], [*headers, "Phone"]),
        by=OWNER.user_id,
        source_name="Acme Data",
    )
    assert list(changed.mapping) == [*mapping, "phone"]
    assert 'new columns "Phone"' in changed.structure_note


# The address check before a first email


async def test_a_dead_domain_is_held_before_its_first_email() -> None:
    world = await _world()
    world.domain_check = FakeDomainCheck(dead={"hospital-dead.example.org"})
    campaign = await _campaign(world)
    rows = [
        ["Avery Abbot", "avery@hospital-a.example.org", "CFO", "Hospital A", "verified", "", ""],
        ["Quinn Upton", "quinn@hospital-dead.example.org", "CFO", "Hospital Q", "verified", "", ""],
    ]
    batch = await world.imports.preview(
        TENANT, filename="two.csv", data=_csv(rows), by=OWNER.user_id, campaign_id=campaign.id
    )
    await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])
    await _approve_all(world, campaign.id)
    await world.campaigns.launch(TENANT, campaign.id, by=OWNER.user_id, administrator=True)
    await _passes(world, 1)

    quinn = _lead(world, "quinn@hospital-dead.example.org")
    held = next(
        item for item in world.campaign_rows.enrolment_rows.values() if item.lead_id == quinn.id
    )
    assert held.state == "held" and held.rule == "mx"
    assert "hospital-dead.example.org does not accept email" in held.reason
    assert [send.to_address for send in world.sends.rows.values()] == [
        "avery@hospital-a.example.org"
    ]
    # One question per domain per day.
    assert sorted(world.domain_check.asked) == [
        "hospital-a.example.org",
        "hospital-dead.example.org",
    ]
    day = [MONDAY]
    domains = MailDomains(check=world.domain_check, cache=world.domain_checks, clock=lambda: day[0])
    assert await domains.accepts(TENANT, "x@hospital-dead.example.org") is False
    assert len(world.domain_check.asked) == 2
    day[0] = MONDAY + timedelta(days=1)
    assert await domains.accepts(TENANT, "x@hospital-dead.example.org") is False
    assert len(world.domain_check.asked) == 3
    # A domain that cannot be checked holds nobody.
    world.domain_check.unsure.add("hospital-maybe.example.org")
    assert await domains.accepts(TENANT, "x@hospital-maybe.example.org") is None


def test_the_dns_reader_reads_mx_answers_without_the_network() -> None:
    def name(text: str) -> bytes:
        return b"".join(bytes([len(part)]) + part.encode() for part in text.split(".")) + b"\0"

    question = name("example.org") + struct.pack(">HH", 15, 1)
    answer = (
        b"\xc0\x0c"
        + struct.pack(">HHIH", 15, 1, 300, 2 + len(name("mx.example.org")))
        + struct.pack(">H", 10)
        + name("mx.example.org")
    )
    packet = struct.pack(">HHHHHH", 7, 0x8180, 1, 1, 0, 0) + question + answer
    assert parse_mx(packet, 7) == (0, ["mx.example.org"])
    nxdomain = struct.pack(">HHHHHH", 9, 0x8183, 1, 0, 0, 0) + question
    assert parse_mx(nxdomain, 9) == (3, [])
    with pytest.raises(ValueError):
        parse_mx(packet, 8)

    # With no resolver, a name that does not resolve is "cannot tell", never "dead".
    import socket

    def nowhere(*_: object) -> object:
        raise socket.gaierror(socket.EAI_NONAME, "not found")

    check = DnsDomainCheck(nameservers=[], resolve=nowhere)
    assert check.accepts_mail("nowhere.example.org") is None
    assert DnsDomainCheck(nameservers=[], resolve=lambda *_: []).accepts_mail("a.example.org")


# Organizations


def test_organization_keys() -> None:
    assert name_key("The Acme Clinic, Inc.") == "acme clinic"
    assert org_key("pat@acme.example.org", "Acme").key == "domain:acme.example.org"
    assert org_key("pat@gmail.com", "Acme Clinic LLC").key == "name:acme clinic"
    assert org_key("pat@gmail.com", "").empty
    assert person_key("Dr. Pat", "O'Lee") == "drpat olee"
    assert person_key("Pat", "") == ""


async def test_two_people_at_one_hospital_and_one_person_at_two() -> None:
    world = await _world()
    rows = [
        ["Pat Lee", "pat@hospital-a.example.org", "CFO", "Hospital A", "", "", ""],
        ["Kim Ray", "kim@hospital-a.example.org", "COO", "Hospital A", "", "", ""],
        ["Pat Lee", "pat.lee@hospital-b.example.org", "CFO", "Hospital B", "", "", ""],
        ["Lou Fox", "lou@hospital-c.example.org", "CEO", "Hospital C", "", "now at Hospital D", ""],
    ]
    batch = await world.imports.preview(
        TENANT, filename="orgs.csv", data=_csv(rows), by=OWNER.user_id
    )
    moved = {item.email: item.moved for item in batch.diff}
    assert moved["pat@hospital-a.example.org"] == "Listed at Hospital A and at Hospital B."
    assert moved["pat.lee@hospital-b.example.org"] == "Listed at Hospital A and at Hospital B."
    assert moved["kim@hospital-a.example.org"] == ""
    assert moved["lou@hospital-c.example.org"] == "The notes say this person moved or left."
    await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])

    orgs, total = await world.orgs.list(TENANT, query="", limit=10, offset=0)
    assert total == 3
    assert (orgs[0].name, orgs[0].people) == ("Hospital A", 2)
    pat_a = _lead(world, "pat@hospital-a.example.org")
    kim = _lead(world, "kim@hospital-a.example.org")
    assert pat_a.org_id == kim.org_id is not None
    assert pat_a.moved and _lead(world, "lou@hospital-c.example.org").moved

    # Across files: the same name at another hospital is flagged too.
    later = [["Kim Ray", "kim.ray@hospital-z.example.org", "COO", "Hospital Z", "", "", ""]]
    again = await world.imports.preview(
        TENANT, filename="later.csv", data=_csv(later), by=OWNER.user_id
    )
    [item] = [found for found in again.diff if found.kind != "missing"]
    assert item.kind == "new"
    assert item.moved == "Listed at Hospital A and at Hospital Z."


async def test_the_organization_limit_counts_organizations_not_just_domains() -> None:
    world = await _world()
    campaign = await _campaign(world)
    rows = [
        ["Ann Bee", "ann.bee@gmail.com", "Owner", "Acme Clinic", "", "", ""],
        ["Cal Dee", "cal.dee@gmail.com", "Manager", "Acme Clinic, LLC", "", "", ""],
        ["Eve Fay", "eve.fay@gmail.com", "Owner", "Other Clinic", "", "", ""],
    ]
    batch = await world.imports.preview(
        TENANT, filename="clinics.csv", data=_csv(rows), by=OWNER.user_id, campaign_id=campaign.id
    )
    await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])
    states = {
        world.leads.rows[item.lead_id].email: (item.state, item.reason)
        for item in world.campaign_rows.enrolment_rows.values()
    }
    assert states["ann.bee@gmail.com"][0] == "eligible"
    assert states["eve.fay@gmail.com"][0] == "eligible"
    assert states["cal.dee@gmail.com"] == (
        "held",
        "Someone at Acme Clinic is already in this campaign (limit 1 per organization).",
    )


async def test_do_not_contact_on_an_organization_or_domain_stops_everyone_there() -> None:
    world = await _world()
    campaign = await _campaign(world)
    rows = [
        ["Ann Bee", "ann@hospital-a.example.org", "CFO", "Hospital A", "", "", ""],
        ["Bo Cole", "bo@hospital-b.example.org", "CFO", "Hospital B", "", "", ""],
        ["Cy Dunn", "cy@hospital-c.example.org", "CFO", "Hospital C", "", "", ""],
    ]
    batch = await world.imports.preview(
        TENANT, filename="three.csv", data=_csv(rows), by=OWNER.user_id, campaign_id=campaign.id
    )
    await world.imports.apply(TENANT, batch.id, by=OWNER.user_id, groups=["new"], keys=[])
    bo = _lead(world, "bo@hospital-b.example.org")
    assert bo.org_id is not None
    await world.orgs.set_do_not_contact(TENANT, bo.org_id, stop=True, by=OWNER.user_id)
    await world.orgs.set_domain(TENANT, "@Hospital-C.example.org", stop=True, by=OWNER.user_id)
    await _approve_all(world, campaign.id)
    reasons = {
        world.leads.rows[item.lead_id].email: (item.state, item.reason)
        for item in world.campaign_rows.enrolment_rows.values()
    }
    assert reasons["ann@hospital-a.example.org"][0] == "approved"
    assert reasons["bo@hospital-b.example.org"] == (
        "held",
        "Hospital B is marked do not contact.",
    )
    assert reasons["cy@hospital-c.example.org"] == (
        "held",
        "Everyone at hospital-c.example.org is marked do not contact.",
    )
    # A new file never adds anyone at a blocked organization.
    more = [["Di Ely", "di@hospital-b.example.org", "COO", "Hospital B", "", "", ""]]
    again = await world.imports.preview(
        TENANT, filename="more.csv", data=_csv(more), by=OWNER.user_id
    )
    assert [(item.kind, item.reason) for item in again.diff if item.kind != "missing"] == [
        ("stopped", "Hospital B is marked do not contact.")
    ]
    # Sam's main sequence leaves them alone too.
    await world.desk.add_lead(
        TENANT,
        clean_lead(email="ed@hospital-c.example.org", first_name="Ed", last_name="", company=""),
    )
    waiting = {lead.email for lead in await world.sends.unsent_leads(TENANT, limit=50)}
    assert "ed@hospital-c.example.org" not in waiting
    # Lifting it lets them be emailed again.
    await world.orgs.set_domain(TENANT, "hospital-c.example.org", stop=False, by=OWNER.user_id)
    waiting = {lead.email for lead in await world.sends.unsent_leads(TENANT, limit=50)}
    assert "ed@hospital-c.example.org" in waiting
    assert "outreach.org.do_not_contact" in world.audit.actions()


async def test_a_running_campaign_takes_no_new_people_from_an_import() -> None:
    world = await _world()
    campaign = await _running(world)
    with pytest.raises(ConflictError, match="not running"):
        await world.imports.preview(
            TENANT,
            filename="more.csv",
            data=_csv(REVISED_FILE),
            by=OWNER.user_id,
            campaign_id=campaign.id,
        )
    assert world.now >= MONDAY + timedelta(days=1)


async def test_the_campaign_intake_keeps_its_upload_as_a_batch() -> None:
    from connect.modules.outreach.tests.test_campaigns import _planned

    world = await _world()
    await _planned(world)
    [batch] = await world.imports.batches(TENANT, limit=10, offset=0)
    assert batch.origin == "campaigns" and batch.filename == "contacts.csv"
    assert batch.counts["contacts"] > 100
    some = next(iter(world.leads.rows.values()))
    fields = {item.field for item in await world.imports.sources(TENANT, some.id)}
    assert "email" in fields
    # People are linked to their organizations.
    assert all(lead.org_id is not None for lead in world.leads.rows.values())
