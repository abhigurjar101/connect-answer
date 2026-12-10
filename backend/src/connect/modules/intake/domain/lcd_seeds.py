"""Base qualification rules drafted by Connect Answer from the most common DME LCDs.

These ship with the app. A person adds them to an organization with "Add the Medicare
drafts" on Intake's Rules screen: each becomes a DRAFT base rule set of that organization,
never an approved one. Nothing applies until a person (at the client, or Connect Answer's
staff) checks it against the current LCD and approves it.

They were written from Connect Answer's knowledge of each LCD, conservatively: where a
policy has an exception or a detail a question cannot settle, the question sends the order
to a person rather than passing it. No LCD version number is written here (none was
checked against cms.gov when they were drafted): the version is filled from the loaded LCD
reference when the drafts are added, and stays empty when no reference is loaded. The HCPCS
code lists are also drafted and must be checked.

Since 1 December 2026 (owner decision P28, wireframe W4) each set lists the documents for
each order type: the LCD's first-coverage criteria for a new setup or a resupply (as
drafted before), a "Replacement" block (a new order, records that the item is still needed,
and why it is replaced: past its reasonable useful lifetime, or lost, stolen or damaged
beyond repair with a report or statement), and a "Recertification" block (for PAP the
face-to-face re-evaluation from day 31 to day 91 and the adherence download; for the
others records of continued need from the last 12 months and proof of continued use). They
come from the LCDs and Medicare's general DMEPOS documentation rules, written from Connect
Answer's knowledge, not checked line by line against the current LCDs and policy articles.
An organization that added the first edition gets this one as a new draft version.
"""

from __future__ import annotations

from dataclasses import dataclass

from connect.modules.intake.domain.lcd import LcdCitation
from connect.modules.intake.domain.orders import DocumentKind
from connect.modules.intake.domain.rules import Group, Node, Requirement

SEED_NOTICE = (
    "Drafted from the LCD by Connect Answer. Check against the current LCD before approving."
)

SEED_EDITION = 2
"""1: the first-coverage criteria only (29 November 2026). 2: also the documents for a
replacement and a recertification (1 December 2026)."""

EDITION_2_TYPES: frozenset[str] = frozenset({"replacement", "recertification"})


def edition_of(root: Group) -> int:
    """2 when a block or a requirement of the set is for a replacement or a
    recertification, else 1. How "Add the Medicare drafts" knows a set has the newer
    edition, whatever its version number or who changed it."""

    def newer(node: Node) -> bool:
        if EDITION_2_TYPES & set(node.order_types):
            return True
        return isinstance(node, Group) and any(newer(child) for child in node.children)

    return 2 if newer(root) else 1


@dataclass(frozen=True, slots=True)
class Seed:
    """One drafted base rule set: its primary code (the rule set's item code), every code
    it covers, the LCD it cites and its blocks."""

    hcpcs: str
    name: str
    lcd: LcdCitation
    codes: tuple[str, ...]
    root: Group


def _q(key: str, text: str, *codes: str) -> Requirement:
    return Requirement("question", key, text, codes=tuple(codes))


def _doc(kind: DocumentKind, label: str, *, types: tuple[str, ...] = ()) -> Requirement:
    return Requirement("document", kind, label, order_types=types)


def _all(
    *children: Node, label: str = "", codes: tuple[str, ...] = (), types: tuple[str, ...] = ()
) -> Group:
    return Group("all", tuple(children), label, codes, types)


def _any(*children: Node, label: str = "", codes: tuple[str, ...] = ()) -> Group:
    return Group("any", tuple(children), label, codes)


FIRST: tuple[str, ...] = ("new_setup", "resupply")
"""The order types the LCD's first-coverage criteria are asked of, as before order types."""
NEW_ORDER: tuple[str, ...] = ("new_setup", "resupply", "replacement")
"""The order types that need a new standard written order. A recertification continues
the order on file; its block asks whether one is on file."""

_ORDER = _doc("prescription", "A signed standard written order", types=NEW_ORDER)


def _first(*children: Node) -> Group:
    """The LCD's first-coverage criteria, for a new setup or a resupply."""
    return _all(*children, label="First coverage: new setup or resupply", types=FIRST)


def _replacement(prefix: str, item: str, *extra: Node) -> Group:
    """What Medicare's general DMEPOS rules ask of a replacement: a new order (the
    `_ORDER` above), records that the patient still needs the item, and the reason: past
    the reasonable useful lifetime, or lost, stolen or damaged beyond repair."""
    return _all(
        _doc(
            "chart_notes",
            f"Medical records from the treating practitioner showing the patient still needs"
            f" the {item}",
        ),
        _q(
            f"{prefix}_replacement_still_needed",
            f"Does a recent record from the treating practitioner show the patient still needs"
            f" and uses the {item}?",
        ),
        *extra,
        _any(
            _q(
                f"{prefix}_replacement_lifetime",
                f"Has the patient had the {item} being replaced for at least its reasonable"
                " useful lifetime (5 years for most equipment, from the day it was delivered)?",
            ),
            _all(
                _doc(
                    "other",
                    "A police, fire or insurance report for a theft or a fire, or a written"
                    " statement of how the item was lost or damaged",
                ),
                _q(
                    f"{prefix}_replacement_loss",
                    f"Does the record say how the {item} was lost, stolen or damaged beyond"
                    " repair (repair would cost more than 60 percent of a new one), for example"
                    " a police report for a theft?",
                ),
                label="Lost, stolen or damaged beyond repair",
            ),
            label="Why it is replaced",
        ),
        label="Replacement",
        types=("replacement",),
    )


def _order_on_file(prefix: str) -> Requirement:
    return _q(
        f"{prefix}_order_on_file",
        "Is a standard written order on file for this item: the first one, or a new one when"
        " the item, the quantity or the practitioner changed?",
    )


def _continued(prefix: str, item: str, *extra: Node, label: str = "") -> Group:
    """Continued coverage of a rental or of supplies under Medicare's general DMEPOS
    documentation rules: records of continued need from the last 12 months, and proof the
    patient still uses the item."""
    return _all(
        _doc(
            "chart_notes",
            f"Medical records from the last 12 months showing the patient still needs the {item}",
        ),
        _q(
            f"{prefix}_continued_need",
            f"Does a record from the treating practitioner dated within the last 12 months show"
            f" the patient still needs the {item}?",
        ),
        _q(
            f"{prefix}_continued_use",
            f"Does the record show the patient still uses the {item}, for example a statement"
            " from the patient or a caregiver, or a usage report?",
        ),
        _order_on_file(prefix),
        *extra,
        label=label or "Recertification: continued need and use",
        types=("recertification",),
    )


def _root(
    *first: Node, replacement: Group, recertification: Group, more: tuple[Node, ...] = ()
) -> Group:
    """A drafted set: the order, the first-coverage criteria (as drafted on 29 November
    2026), then what a replacement and a recertification need (1 December 2026), and any
    block for one order type only (`more`)."""
    return _all(_ORDER, _first(*first), replacement, recertification, *more)


PAP = Seed(
    hcpcs="E0601",
    name="Positive airway pressure (PAP) devices for obstructive sleep apnea",
    lcd=LcdCitation(
        "L33718",
        None,
        "Positive Airway Pressure (PAP) Devices for the Treatment of Obstructive Sleep Apnea",
    ),
    codes=("E0601", "E0470", "E0471"),
    root=_root(
        _q(
            "pap_face_to_face_before_test",
            "Before the sleep test, did the treating practitioner see the patient in person or"
            " by telehealth and assess them for obstructive sleep apnea?",
        ),
        _doc("study", "The sleep test report"),
        _q(
            "pap_test_qualified",
            "Was the sleep test a Medicare-covered sleep test (a facility polysomnogram or a"
            " home sleep test) interpreted by a qualified physician?",
        ),
        _any(
            _q(
                "pap_ahi_15_or_more",
                "Does the sleep test show an AHI or RDI of 15 or more events per hour, with at"
                " least 30 recorded events?",
            ),
            _all(
                _q(
                    "pap_ahi_5_to_14",
                    "Does the sleep test show an AHI or RDI from 5 through 14 events per hour,"
                    " with at least 10 recorded events?",
                ),
                _q(
                    "pap_ahi_5_to_14_with_symptoms",
                    "Does the record document excessive daytime sleepiness, impaired cognition,"
                    " a mood disorder or insomnia, or hypertension, ischemic heart disease or a"
                    " history of stroke?",
                ),
                label="AHI or RDI 5 to 14, with a symptom or condition",
            ),
            label="The sleep test result qualifies",
        ),
        _all(
            _q(
                "pap_e0470_cpap_tried",
                "Was a CPAP device (E0601) tried and shown not to work, or not tolerated, in a"
                " therapeutic trial in a facility or at home, despite a proper mask fit and"
                " pressure settings?",
            ),
            label="Bilevel without a backup rate (E0470)",
            codes=("E0470",),
        ),
        _all(
            _q(
                "pap_e0471_reason",
                "Does the record give a reason other than obstructive sleep apnea for a bilevel"
                " device with a backup rate (E0471)? The PAP LCD does not cover E0471 for"
                " obstructive sleep apnea alone; a person checks the coverage policy that"
                " applies.",
            ),
            label="Bilevel with a backup rate (E0471)",
            codes=("E0471",),
        ),
        replacement=_replacement(
            "pap",
            "PAP device",
            _q(
                "pap_replacement_face_to_face",
                "Did the treating practitioner see the patient in person or by telehealth and"
                " document that the patient still uses the PAP device and benefits from it? A"
                " new sleep test and a new trial are not needed for a replacement.",
            ),
        ),
        recertification=_all(
            _doc(
                "chart_notes",
                "Notes of the face-to-face re-evaluation between day 31 and day 91 after PAP"
                " was started",
            ),
            _q(
                "pap_recert_reevaluation",
                "Did the treating practitioner see the patient in person or by telehealth"
                " between day 31 and day 91 after PAP was started, and document that the"
                " symptoms of sleep apnea improved?",
            ),
            _doc("study", "The PAP device's usage (adherence) download"),
            _q(
                "pap_recert_adherence",
                "Does the usage download show use of 4 hours or more a night on at least 70"
                " percent of nights in 30 nights in a row, within the first 3 months? If not,"
                " Medicare asks for a new face-to-face re-evaluation and a repeat sleep test in"
                " a facility before PAP is covered again; a person checks the LCD.",
            ),
            _order_on_file("pap"),
            label="Recertification: continued coverage after the first 3 months",
            types=("recertification",),
        ),
    ),
)

_OXYGEN_PORTABLE = ("E0431", "E0433", "E0434", "E1392", "K0738")

OXYGEN = Seed(
    hcpcs="E1390",
    name="Oxygen and oxygen equipment",
    lcd=LcdCitation("L33797", None, "Oxygen and Oxygen Equipment"),
    codes=(
        "E1390",
        "E1391",
        "E0424",
        "E0439",
        "E0441",
        "E0442",
        "E0443",
        "E0444",
        *_OXYGEN_PORTABLE,
    ),
    root=_root(
        _q(
            "oxygen_practitioner_evaluated",
            "Did the treating practitioner evaluate the patient for the condition oxygen is"
            " ordered for, and expect oxygen to improve it?",
        ),
        _doc("study", "The blood gas or oxygen saturation test"),
        _q(
            "oxygen_test_by_qualified_provider",
            "Was the qualifying blood gas or oxygen saturation test done by a qualified"
            " provider or laboratory, and not by the oxygen supplier?",
        ),
        _any(
            _q(
                "oxygen_group_1",
                "Does a test show an arterial PO2 at or below 55 mm Hg, or an oxygen saturation"
                " at or below 88 percent, at rest, during exercise or during sleep?",
            ),
            _all(
                _q(
                    "oxygen_group_2_values",
                    "Does a test show an arterial PO2 of 56 to 59 mm Hg, or an oxygen saturation"
                    " of 89 percent?",
                ),
                _q(
                    "oxygen_group_2_condition",
                    "Does the record show dependent edema suggesting congestive heart failure,"
                    " pulmonary hypertension or cor pulmonale, or a hematocrit over 56 percent?",
                ),
                label="PO2 56 to 59 or saturation 89, with a related condition",
            ),
            label="The test result qualifies",
        ),
        _q(
            "oxygen_alternatives",
            "Does the record show other treatments were tried or considered and found not enough?",
        ),
        _all(
            _q(
                "oxygen_mobile_in_home",
                "Is the patient mobile within the home, so portable oxygen is needed?",
            ),
            label="Portable oxygen",
            codes=_OXYGEN_PORTABLE,
        ),
        replacement=_replacement("oxygen", "oxygen equipment"),
        recertification=_continued(
            "oxygen",
            "oxygen",
            _q(
                "oxygen_recert_retest",
                "If the current oxygen LCD asks for a repeat blood gas or oxygen saturation test"
                " for this patient (for example in the first 90 days for group II), was it done"
                " and does it still qualify? A person checks the current LCD: the retesting"
                " rules changed in recent revisions.",
            ),
            label="Recertification: continued oxygen",
        ),
    ),
)

WHEELCHAIR = Seed(
    hcpcs="K0001",
    name="Manual wheelchair bases",
    lcd=LcdCitation("L33788", None, "Manual Wheelchair Bases"),
    codes=("K0001", "K0002", "K0003", "K0004", "K0005", "K0006", "K0007"),
    root=_root(
        _q(
            "mwb_limits_daily_activities",
            "Does the record show a mobility limitation that keeps the patient from doing"
            " daily activities in the home, such as toileting, feeding, dressing, grooming and"
            " bathing?",
        ),
        _q(
            "mwb_cane_walker_not_enough",
            "Does the record show a properly fitted cane or walker cannot safely resolve the"
            " mobility limitation?",
        ),
        _q(
            "mwb_home_access",
            "Does the record show the home has enough room, surfaces and access for a manual"
            " wheelchair?",
        ),
        _q(
            "mwb_will_improve_and_use",
            "Does the record show a manual wheelchair will significantly improve the patient's"
            " daily activities and that they will use it regularly in the home?",
        ),
        _any(
            _q(
                "mwb_self_propel",
                "Can the patient self-propel the wheelchair safely in the home during a typical"
                " day?",
            ),
            _q(
                "mwb_caregiver",
                "Is a caregiver available, willing and able to help with the wheelchair?",
            ),
            label="The patient or a caregiver can use it",
        ),
        _all(
            _q(
                "mwb_k0002_lower_seat",
                "Does the patient need a lower seat height (17 to 18 inches) because of short"
                " stature, or to reach the ground with their feet to propel the chair?",
            ),
            label="Standard hemi wheelchair (K0002)",
            codes=("K0002",),
        ),
        _all(
            _q(
                "mwb_k0003_lightweight",
                "Is the patient unable to self-propel a standard wheelchair, but able to and"
                " does self-propel a lightweight one?",
            ),
            label="Lightweight wheelchair (K0003)",
            codes=("K0003",),
        ),
        _all(
            _q(
                "mwb_k0004_high_strength",
                "Does the patient self-propel a high-strength lightweight wheelchair but not a"
                " standard or lightweight one, or need a seating position those cannot give?",
            ),
            label="High-strength lightweight wheelchair (K0004)",
            codes=("K0004",),
        ),
        _all(
            _q(
                "mwb_k0005_ultralight",
                "Is the patient a full-time manual wheelchair user who needs individualized"
                " fitting and adjustments the ultralightweight wheelchair (K0005) gives? A"
                " person checks the LCD's K0005 conditions.",
            ),
            label="Ultralightweight wheelchair (K0005)",
            codes=("K0005",),
        ),
        _all(
            _q(
                "mwb_k0006_heavy_duty",
                "Does the patient weigh more than 250 pounds, or have severe spasticity?",
            ),
            label="Heavy-duty wheelchair (K0006)",
            codes=("K0006",),
        ),
        _all(
            _q("mwb_k0007_extra_heavy", "Does the patient weigh more than 300 pounds?"),
            label="Extra heavy-duty wheelchair (K0007)",
            codes=("K0007",),
        ),
        replacement=_replacement("mwb", "manual wheelchair"),
        recertification=_continued("mwb", "manual wheelchair"),
    ),
)

NEBULIZER = Seed(
    hcpcs="E0570",
    name="Nebulizers",
    lcd=LcdCitation("L33370", None, "Nebulizers"),
    codes=("E0570", "E0574", "E0575", "E0580", "E0585"),
    root=_root(
        _q(
            "neb_drug_ordered",
            "Is a drug to be given by the nebulizer named in the order, with its dose and how"
            " often?",
        ),
        _q(
            "neb_covered_condition",
            "Does the record show a condition the nebulizer LCD covers for that drug, such as"
            " obstructive pulmonary disease (for example COPD, asthma or bronchiectasis) or"
            " cystic fibrosis?",
        ),
        _all(
            _q(
                "neb_e0574_reason",
                "Does the record explain why an ultrasonic or other special nebulizer is needed"
                " instead of a standard nebulizer with a compressor (E0570)? A person checks the"
                " LCD's conditions for this code.",
            ),
            label="Ultrasonic or other special nebulizers",
            codes=("E0574", "E0575", "E0580", "E0585"),
        ),
        replacement=_replacement("neb", "nebulizer"),
        recertification=_continued(
            "neb",
            "nebulizer",
            _q(
                "neb_recert_drug",
                "Is the drug given by the nebulizer still prescribed, with its dose and how often?",
            ),
        ),
    ),
)

_CGM_SUPPLIES = ("A4238", "A4239")
_CGM = ("E2102", "E2103", *_CGM_SUPPLIES)

GLUCOSE = Seed(
    hcpcs="E0607",
    name="Glucose monitors",
    lcd=LcdCitation("L33822", None, "Glucose Monitors"),
    codes=("E0607", "E2100", "E2101", *_CGM),
    root=_root(
        _q("glucose_diabetes", "Does the record show the patient has diabetes mellitus?"),
        _all(
            _q(
                "glucose_bgm_trained",
                "Does the record show the patient or a caregiver was trained to use the meter,"
                " and say how often the patient is to test?",
            ),
            label="Blood glucose meters",
            codes=("E0607", "E2100", "E2101"),
        ),
        _all(
            _q(
                "glucose_e2100_vision",
                "Does the record show a visual impairment severe enough to need a meter with a"
                " voice synthesizer?",
            ),
            label="Meter with a voice synthesizer (E2100)",
            codes=("E2100",),
        ),
        _all(
            _q(
                "glucose_e2101_dexterity",
                "Does the record show an impairment of manual dexterity severe enough to need a"
                " meter with an integrated lancing device?",
            ),
            label="Meter with an integrated lancing device (E2101)",
            codes=("E2101",),
        ),
        _all(
            _any(
                _q("glucose_cgm_insulin", "Is the patient treated with insulin?"),
                _q(
                    "glucose_cgm_hypoglycemia",
                    "Does the record show problematic hypoglycemia: repeated glucose readings"
                    " under 54 mg/dL, or at least one episode needing help from another person?",
                ),
                label="Insulin or problematic hypoglycemia",
            ),
            _q(
                "glucose_cgm_visit",
                "Did the treating practitioner see the patient in person or by telehealth in the"
                " 6 months before ordering the monitor, to review their diabetes control?",
            ),
            _q(
                "glucose_cgm_as_labelled",
                "Is the monitor ordered for a use its FDA labelling allows?",
            ),
            label="Continuous glucose monitors",
            codes=_CGM,
        ),
        replacement=_replacement("glucose", "glucose monitor"),
        recertification=_continued(
            "glucose",
            "glucose monitor",
            _all(
                _q(
                    "glucose_cgm_six_month_visit",
                    "Did the treating practitioner see the patient in person or by telehealth"
                    " in the last 6 months to review their use of the continuous glucose"
                    " monitor and their diabetes treatment plan?",
                ),
                label="Continuous glucose monitors",
                codes=_CGM,
            ),
        ),
        more=(
            _all(
                _q(
                    "glucose_refill_request",
                    "Does the record show the patient or a caregiver asked for this refill and"
                    " said how much is left, no sooner than 14 days before delivery, with"
                    " delivery no sooner than 10 days before the current supplies run out? A"
                    " person checks the refill rules of the DMEPOS policy.",
                ),
                label="Refill of CGM supplies",
                codes=_CGM_SUPPLIES,
                types=("resupply", "recertification"),
            ),
        ),
    ),
)

_BED_SEMI_ELECTRIC = ("E0260", "E0261", "E0294", "E0295")
_BED_VARIABLE = ("E0255", "E0256", "E0292", "E0293")
_BED_TOTAL_ELECTRIC = ("E0265", "E0266", "E0296", "E0297")

HOSPITAL_BED = Seed(
    hcpcs="E0250",
    name="Hospital beds",
    lcd=LcdCitation("L33820", None, "Hospital Beds and Accessories"),
    codes=(
        "E0250",
        "E0251",
        "E0290",
        "E0291",
        *_BED_VARIABLE,
        *_BED_SEMI_ELECTRIC,
        *_BED_TOTAL_ELECTRIC,
        "E0301",
        "E0302",
        "E0303",
        "E0304",
    ),
    root=_root(
        _any(
            _q(
                "bed_positioning",
                "Does the patient's condition need body positions an ordinary bed cannot give,"
                " for example to relieve pain or prevent contractures?",
            ),
            _q(
                "bed_head_raised",
                "Does the patient need the head of the bed raised more than 30 degrees most of"
                " the time because of congestive heart failure, chronic lung disease or"
                " aspiration, with pillows or wedges considered first?",
            ),
            _q(
                "bed_attachments",
                "Does the patient need traction or another attachment that cannot be fixed to an"
                " ordinary bed?",
            ),
            label="The bed is needed for one of the LCD's reasons",
        ),
        _all(
            _q(
                "bed_variable_height",
                "Does the patient need a bed height different from a fixed-height bed to get to"
                " a chair, wheelchair or standing position?",
            ),
            label="Variable height beds",
            codes=_BED_VARIABLE,
        ),
        _all(
            _q(
                "bed_semi_electric",
                "Does the patient need frequent or immediate changes of body position?",
            ),
            label="Semi-electric beds",
            codes=_BED_SEMI_ELECTRIC,
        ),
        _all(
            _q(
                "bed_total_electric",
                "Is there a reason beyond convenience for an electric height adjustment? The LCD"
                " treats total electric beds as not reasonable and necessary; a person checks.",
            ),
            label="Total electric beds",
            codes=_BED_TOTAL_ELECTRIC,
        ),
        _all(
            _q("bed_over_350", "Does the patient weigh more than 350 pounds?"),
            label="Heavy-duty extra-wide beds (E0301, E0303)",
            codes=("E0301", "E0303"),
        ),
        _all(
            _q("bed_over_600", "Does the patient weigh more than 600 pounds?"),
            label="Extra heavy-duty beds (E0302, E0304)",
            codes=("E0302", "E0304"),
        ),
        replacement=_replacement("bed", "hospital bed"),
        recertification=_continued("bed", "hospital bed"),
    ),
)

SEEDS: tuple[Seed, ...] = (PAP, OXYGEN, WHEELCHAIR, NEBULIZER, GLUCOSE, HOSPITAL_BED)
"""Every drafted base rule set, in the order the Rules screen offers them."""

SEED_LCDS: frozenset[str] = frozenset(seed.lcd.id for seed in SEEDS)
