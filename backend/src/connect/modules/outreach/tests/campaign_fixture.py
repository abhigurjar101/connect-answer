"""The synthetic acceptance fixture for campaigns: a contacts file in four groups, shaped
like a real consulting client's (notes that say to check first, certainty in prose, rows
not ready, backup contacts, a recruiting-like group), a 4-email Word document and a
1-email Word document. Every person and address is made up (`*.example.org`).

The contacts file is committed (`fixtures/campaign_contacts.csv`); the Word documents are
made here, in the test, so the reader is tested on real .docx files."""

from __future__ import annotations

import io
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"

DME = "Hospitals that run a DME"
SYSTEMS = "Health system outreach"
SOLD = "Hospitals that sold their DME 5+ years ago"
CANDIDATES = "DME leader candidates"

FOUR_EMAILS = "DME hospital email series.docx"
ONE_EMAIL = "Sold DME outreach.docx"

SIGNATURE = ("Sincerely,", "Pat Morgan", "President, Example Advisory Group")


def contacts_csv() -> bytes:
    return (FIXTURES / "campaign_contacts.csv").read_bytes()


def _signed(document: object) -> None:
    """The signature as one paragraph with line breaks, as Word keeps it."""
    paragraph = document.add_paragraph()  # type: ignore[attr-defined]
    for index, line in enumerate(SIGNATURE):
        run = paragraph.add_run(line)
        if index < len(SIGNATURE) - 1:
            run.add_break()


def _save(document: object) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)  # type: ignore[attr-defined]
    return buffer.getvalue()


def four_email_doc() -> bytes:
    import docx

    document = docx.Document()
    emails = (
        (
            "Email 1 Introduction",
            "Is your hospital-owned DME ready for what is next?",
            [
                "I lead Example Advisory Group. We help hospital DME teams plan ahead.",
                "Would you be open to a 30-minute conversation? There is no cost or obligation.",
            ],
        ),
        (
            "Email 2 Technology and Operations",
            "Is your DME technology helping or holding you back?",
            [
                "When did someone last take an independent look at your DME systems?",
                "Would you be open to a 30-minute conversation?",
            ],
        ),
        (
            "Email 3 Competitive Bidding",
            "Does your DME have a competitive bidding strategy?",
            ["The published schedule for the next round:"],
        ),
        (
            "Email 4 Profitability",
            "How does your DME's net income compare?",
            [
                "A straightforward question: how do your margins compare with your peers?",
                "Would you be open to a 30-minute conversation?",
            ],
        ),
    )
    for heading, subject, paragraphs in emails:
        document.add_paragraph(heading, style="Title")
        document.add_paragraph(f"Subject: {subject}")
        document.add_paragraph("Hi [First Name],")
        for text in paragraphs:
            document.add_paragraph(text)
        if heading.startswith("Email 3"):
            document.add_paragraph("December 1, 2026: Registration opens.", style="List Bullet")
            document.add_paragraph("March 10, 2027: The bid window closes.", style="List Bullet")
            document.add_paragraph("Would you be open to a 30-minute conversation?")
        _signed(document)
    return _save(document)


def one_email_doc() -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph("Subject: Hospitals that sold their DME: a second look")
    document.add_paragraph("Hi [First Name],")
    document.add_paragraph(
        "Our research shows your hospital sold its DME business some years ago. Many "
        "hospitals are now looking again."
    )
    document.add_paragraph("Would you be open to a 30-minute conversation?")
    _signed(document)
    return _save(document)
