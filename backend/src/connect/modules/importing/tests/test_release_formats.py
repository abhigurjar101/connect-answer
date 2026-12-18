"""Synthetic file matrix. Real codecs and HTTP routes; deterministic OCR and no network."""

from __future__ import annotations

import base64
import io
import json
import struct
import zipfile
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

from connect.hosts.api.errors import install_error_handlers
from connect.integrations.ports import LlmTextDelta, LlmTurnEnd
from connect.modules.importing.api.dependencies import ImportingClient, get_importing
from connect.modules.importing.api.permissions import CHANGE, SEE
from connect.modules.importing.api.routes import router
from connect.modules.importing.application.coordinator import ImportCoordinator
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import TargetRegistry
from connect.modules.importing.application.rollback import RollbackService
from connect.modules.importing.application.summaries import DocumentSummaryService
from connect.modules.importing.domain.security import ALLOWED_EXTENSIONS
from connect.modules.importing.infrastructure.document_summarizer import LlmDocumentSummarizer
from connect.modules.importing.infrastructure.document_text import extract_text
from connect.modules.importing.infrastructure.ocr_extractor import OcrDocumentExtractor
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.infrastructure.parsers.tabular import decode_bytes
from connect.modules.importing.tests.fakes import (
    FakeOcrReader,
    FakeScanner,
    MemoryImportRepository,
    MemoryObjectStore,
    MemoryTargetAdapter,
    NoopDispatcher,
)
from connect.modules.importing.tests.test_document_summary import (
    _docx,
    _image_pdf,
    _Model,
    _png,
    _text_pdf,
)
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow

EMAIL = "sample@alpine.example"
NOTE = "Alpine Clinic requests a review in 7 days."
LINES = [f"Email: {EMAIL}", "Company: Alpine Clinic", f"Notes: {NOTE}"]
DISCHARGE = "No fever. ExampleMed 5 mg. Review in 7 days. Not booked."
IMAGES = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "gif": "GIF",
    "bmp": "BMP",
    "webp": "WEBP",
    "tif": "TIFF",
    "tiff": "TIFF",
}


def _archive(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def _workbook(rows: int = 1, *, macro: bool = False, note: str = NOTE) -> bytes:
    book = openpyxl.Workbook()
    # Keep the untouched default worksheet and an empty final sheet around the data.
    sheet = book.create_sheet("Contacts")
    book.create_sheet("Blank")
    sheet.append(["Email", "Notes"])
    for i in range(rows):
        sheet.append([EMAIL if not i else f"item{i}@alpine.example", note])
    out = io.BytesIO()
    book.save(out)
    if not macro:
        return out.getvalue()
    # Macro-enabled workbook content type; no macros or executable code.
    with zipfile.ZipFile(out) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files["[Content_Types].xml"] = files["[Content_Types].xml"].replace(
        b"openxmlformats-officedocument.spreadsheetml.sheet.main",
        b"ms-excel.sheet.macroEnabled.main",
    )
    return _archive(files)


def _xls(note: str) -> bytes:
    # BIFF2 worksheet with four LABEL records. No legacy writer dependency.
    def record(code: int, payload: bytes) -> bytes:
        return struct.pack("<HH", code, len(payload)) + payload

    data = record(9, struct.pack("<HH", 2, 16)) + record(66, struct.pack("<H", 1252))
    for i, value in enumerate(("Email", "Notes", EMAIL, note)):
        data += record(4, struct.pack("<HH3xB", i // 2, i % 2, len(value)) + value.encode())
    return data + record(10, b"")


def _ods(note: str) -> bytes:
    rows = "".join(
        "<table:table-row>"
        + "".join(f"<table:table-cell><text:p>{v}</text:p></table:table-cell>" for v in row)
        + "</table:table-row>"
        for row in (("Email", "Notes"), (EMAIL, note))
    )
    xml = (
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        '<office:body><office:spreadsheet><table:table table:name="Contacts">'
        f"{rows}</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    return _archive(
        {"mimetype": b"application/vnd.oasis.opendocument.spreadsheet", "content.xml": xml.encode()}
    )


def sample(ext: str, note: str = NOTE) -> bytes:
    lines = [*LINES[:2], f"Notes: {note}"]
    if ext in IMAGES:
        out = io.BytesIO()
        with Image.open(io.BytesIO(_png(lines))) as image:
            image.save(out, format=IMAGES[ext])
        return out.getvalue()
    if ext in {"xlsx", "xlsm"}:
        return _workbook(macro=ext == "xlsm", note=note)
    if ext == "xls":
        return _xls(note)
    if ext == "ods":
        return _ods(note)
    if ext in {"csv", "tsv", "tab"}:
        sep = "," if ext == "csv" else "\t"
        return f"Email{sep}Notes\n{EMAIL}{sep}{note}\n".encode()
    if ext in {"json", "jsonl", "ndjson"}:
        row = {"Email": EMAIL, "Notes": note}
        return json.dumps([row] if ext == "json" else row).encode()
    if ext == "xml":
        return f"<rows><row><Email>{EMAIL}</Email><Notes>{note}</Notes></row></rows>".encode()
    if ext == "vcf":
        return (
            "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alpine Clinic\r\n"
            f"EMAIL:{EMAIL}\r\nNOTE:{note}\r\nEND:VCARD\r\n"
        ).encode()
    if ext == "docx":
        return _docx([note], [["Email", "Notes"], [EMAIL, note]], heading="Contacts")
    if ext == "pdf":
        return _text_pdf("\n".join(lines))
    if ext in {"html", "htm"}:
        return f"<html><body><p>{EMAIL}</p><p>{note}</p></body></html>".encode()
    if ext == "rtf":
        return (r"{\rtf1\ansi " + r"\par ".join(lines) + "}").encode()
    if ext == "zip":
        return _archive({"contacts.csv": sample("csv", note)})
    if ext in {"txt", "md"}:
        return "\n".join(lines).encode()
    raise AssertionError(f"Add a real sample for {ext}")


@contextmanager
def _client(lines: list[str]) -> Generator[TestClient]:
    app = FastAPI()
    install_error_handlers(app)
    repo, store, scanner = MemoryImportRepository(), MemoryObjectStore(), FakeScanner()
    reader = FakeOcrReader([[(line, 0.99) for line in lines]])
    targets = TargetRegistry([MemoryTargetAdapter()])
    coordinator = ImportCoordinator(
        repo=repo,
        store=store,
        targets=targets,
        dispatcher=NoopDispatcher(),
        rollback=RollbackService(repo=repo, targets=targets),
        pipeline=ImportPipeline(
            repo=repo,
            store=store,
            scanner=scanner,
            targets=targets,
            parsers=CompositeFileParser(),
            ocr_extractor=OcrDocumentExtractor(reader=reader, model=None),
        ),
    )
    summaries = DocumentSummaryService(
        repo=repo,
        store=store,
        scanner=scanner,
        summarizer=LlmDocumentSummarizer(text_model=None, reader=reader),
    )
    from sqlalchemy.ext.asyncio import AsyncSession

    session = AsyncSession()
    client = ImportingClient(uuid4(), uuid4(), session, coordinator, targets, 50_000_000, summaries)
    app.dependency_overrides[get_importing] = lambda: client
    for permission in (SEE, CHANGE):
        app.dependency_overrides[permission["dependencies"][0].dependency] = lambda: None
    app.include_router(router)
    with TestClient(app, base_url=f"http://testserver/tenants/{client.tenant_id}/imports/") as http:
        yield http


@pytest.fixture(scope="module")
def api() -> Iterator[TestClient]:
    with _client(LINES) as client:
        yield client


@pytest.fixture(scope="module")
def discharge_api() -> Iterator[TestClient]:
    with _client([*LINES[:2], f"Notes: {DISCHARGE}"]) as client:
        yield client


@pytest.mark.parametrize("ext", sorted(e[1:] for e in ALLOWED_EXTENSIONS))
def test_synthetic_discharge_summary_only(discharge_api: TestClient, ext: str) -> None:
    job = discharge_api.post("jobs", json={"origin": "summary_only"}).json()
    path = f"jobs/{job['id']}"
    filename = f"synthetic.{ext}"
    upload = discharge_api.post(
        f"{path}/files/raw", params={"filename": filename}, content=sample(ext, DISCHARGE)
    )
    assert upload.status_code == 200
    file_id = upload.json()["id"]
    response = discharge_api.post(f"{path}/files/{file_id}/summary")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    summary = response.json()
    assert summary["source"] == "extractive" and summary["file_id"] == file_id
    assert not summary["truncated"] and DISCHARGE in summary["overview"]
    assert discharge_api.get(f"{path}/rows").json()["total"] == 0


@pytest.mark.parametrize("ext", sorted(e[1:] for e in ALLOWED_EXTENSIONS))
@pytest.mark.parametrize("raw", [True, False], ids=["raw", "base64"])
def test_format_lifecycle(api: TestClient, ext: str, raw: bool) -> None:
    data = sample(ext)
    if ext in IMAGES:
        with Image.open(io.BytesIO(data)) as image:
            assert image.format == IMAGES[ext]
            image.verify()
    job = api.post("jobs", json={"entity_type": "outreach.lead"}).json()
    path = f"jobs/{job['id']}"
    filename = f"sample.{ext}"
    upload = (
        api.post(f"{path}/files/raw", params={"filename": filename}, content=data)
        if raw
        else api.post(
            f"{path}/files",
            json={"filename": filename, "content_base64": base64.b64encode(data).decode()},
        )
    )
    assert upload.status_code == 200, upload.text
    fid = upload.json()["id"]
    assert api.get(f"{path}/files").json()["files"][0]["id"] == fid
    for phase in ("before", "after"):
        if phase == "after":
            analysis = api.post(f"{path}/analyze", json={"run_inline": True})
            assert analysis.json()["status"] == "ready_for_review", analysis.text
            rows = api.get(f"{path}/rows").json()["rows"]
            assert len(rows) == 1 and rows[0]["normalized_payload"]["email"] == EMAIL
            assert rows[0]["normalized_payload"]["notes"] == NOTE
            if ext in {"txt", "md", "rtf", "pdf", *IMAGES}:
                assert rows[0]["normalized_payload"]["company"] == "Alpine Clinic"
        response = api.post(f"{path}/files/{fid}/summary")
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        result = response.json()
        assert result["source"] == "extractive" and result["file_id"] == fid
        assert EMAIL in result["overview"] and "7 days" in result["overview"]


def test_labeled_contacts_with_punctuation_and_inline_fields(api: TestClient) -> None:
    content = (
        b"Email: one@office.example  Company: First Team  Notes: Call, then email.\n"
        b"Email: two@office.example\nCompany: Second Team\nNotes: Tuesday; not Monday."
    )
    path = "jobs/" + api.post("jobs", json={}).json()["id"]
    upload = api.post(path + "/files/raw", params={"filename": "cards.txt"}, content=content)
    assert upload.status_code == 200
    response = api.post(path + "/analyze", json={"run_inline": True})
    assert response.status_code == 200
    records = [row["normalized_payload"] for row in api.get(path + "/rows").json()["rows"]]
    assert len(records) == 2
    assert {r["email"]: (r["company"], r["notes"]) for r in records} == {
        "one@office.example": ("First Team", "Call, then email."),
        "two@office.example": ("Second Team", "Tuesday; not Monday."),
    }


def _word_scan(*, mixed: bool, copies: int = 1, in_table: bool = False) -> bytes:
    from docx import Document

    document = Document()
    if mixed:
        document.add_paragraph("Subject Alpha.")
    for _ in range(copies):
        image = io.BytesIO(_png([DISCHARGE]))
        if in_table:
            cell = document.add_table(rows=1, cols=1).cell(0, 0)
            cell.paragraphs[0].add_run().add_picture(image)
        else:
            document.add_picture(image)
    if mixed:
        document.add_paragraph("Subject Beta.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("mixed", [False, True])
def test_word_scan_summary_only(discharge_api: TestClient, archived: bool, mixed: bool) -> None:
    data = _word_scan(mixed=mixed)
    name = "note.docx"
    if archived:
        name, data = "batch.zip", _archive({name: data})
    path = "jobs/" + discharge_api.post("jobs", json={"origin": "summary_only"}).json()["id"]
    upload = discharge_api.post(f"{path}/files/raw", params={"filename": name}, content=data)
    assert upload.status_code == 200
    response = discharge_api.post(f"{path}/files/{upload.json()['id']}/summary")
    assert response.status_code == 200
    summary = response.json()
    text = summary["overview"]
    assert DISCHARGE in text and not summary["truncated"]
    if mixed:
        assert text.index("Subject Alpha.") < text.index(DISCHARGE) < text.index("Subject Beta.")
    assert discharge_api.get(f"{path}/rows").json()["total"] == 0


async def test_word_scan_unavailable_marks_native_text_partial() -> None:
    service = LlmDocumentSummarizer(text_model=None)
    result = await service.summarize(
        filename="note.docx", data=_word_scan(mixed=True), mime_type=""
    )
    assert "Subject Alpha." in result.overview and result.truncated and result.warnings
    with pytest.raises(ValidationError):
        await service.summarize(
            filename="note.zip",
            data=_archive({"note.docx": _word_scan(mixed=False)}),
            mime_type="",
        )


def test_word_scan_unsupported_layout_and_image_limit_are_explicit() -> None:
    table = extract_text("note.docx", _word_scan(mixed=True, in_table=True))
    assert table.truncated and table.warnings and not table.scans
    with pytest.raises(ValidationError, match="upload the images separately"):
        extract_text("only-table.docx", _word_scan(mixed=False, in_table=True))
    data = _word_scan(mixed=True, copies=9)
    result = extract_text("batch.zip", _archive({"a.docx": data, "b.docx": data}))
    assert result.truncated and result.warnings and len(result.scans) == 8


def test_cropped_word_picture_does_not_send_hidden_content_to_recognition() -> None:
    with zipfile.ZipFile(io.BytesIO(_word_scan(mixed=True))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files["word/document.xml"] = files["word/document.xml"].replace(
        b"<a:stretch>", b'<a:srcRect t="50000"/><a:stretch>'
    )
    result = extract_text("cropped.docx", _archive(files))
    assert "Subject Alpha." in result.text and not result.scans
    assert result.truncated and result.warnings


@pytest.mark.parametrize("layout", ["adjacent", "table", "legacy", "header", "footer"])
def test_word_scan_counts_skipped_drawings_without_losing_the_readable_one(layout: str) -> None:
    from docx import Document
    from docx.oxml import OxmlElement

    document = Document()
    document.add_picture(io.BytesIO(_png([DISCHARGE])))
    if layout == "legacy":
        document.element.body.p_lst[0].append(OxmlElement("w:pict"))
    else:
        if layout == "adjacent":
            paragraph = document.add_paragraph()
            paragraph.add_run().add_picture(io.BytesIO(_png(["Left"])))
        elif layout == "table":
            paragraph = document.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
        elif layout == "header":
            paragraph = document.sections[0].header.paragraphs[0]
        else:
            paragraph = document.sections[0].footer.paragraphs[0]
        paragraph.add_run().add_picture(io.BytesIO(_png(["Skipped"])))
    out = io.BytesIO()
    document.save(out)
    result = extract_text("layout.docx", out.getvalue())
    assert len(result.scans) == 1 and result.truncated
    count = 2 if layout == "adjacent" else 1
    assert any(f"Skipped {count} of {count + 1} Word" in warning for warning in result.warnings)


def test_short_pdf_and_windows_text_preserve_exact_words() -> None:
    native = extract_text("short.pdf", _text_pdf("No fever."))
    assert native.text == "No fever." and not native.needs_ocr and not native.scans
    assert decode_bytes("Café".encode("cp1252"))[0] == "Café"


@pytest.mark.parametrize("refusal", [True, False])
async def test_incomplete_answer_is_an_extract_not_an_ai_summary(refusal: bool) -> None:
    from unittest.mock import Mock

    def stream() -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield LlmTextDelta(text='{"overview":"Appointment booked."}')
        yield LlmTurnEnd(stop_reason="refusal" if refusal else "truncated")

    model = Mock()
    model.start.return_value.stream_turn.side_effect = stream
    note = b"No pneumonia. ExampleMed 5 mg daily. Follow up in 7 days. Appointment not booked."
    result = await LlmDocumentSummarizer(text_model=model).summarize(
        filename="note.txt", data=note, mime_type="text/plain"
    )
    assert result.source == "extractive"
    assert "No pneumonia" in result.overview and "5 mg" in result.overview
    assert "Appointment booked" not in result.overview


def test_large_sheet_is_explicitly_partial() -> None:
    result = extract_text("list.xlsx", _workbook(350))
    assert result.truncated and result.warnings and EMAIL in result.text


async def test_mixed_pdf_accounts_for_scanned_page() -> None:
    writer = PdfWriter()
    writer.append(io.BytesIO(sample("pdf")))
    writer.append(io.BytesIO(_image_pdf(sample("png"))))
    data = io.BytesIO()
    writer.write(data)
    text = _Model()
    vision = _Model(vision="No fever. Return to clinic in 7 days.")
    await LlmDocumentSummarizer(text_model=text, vision_model=vision).summarize(
        filename="mixed.pdf", data=data.getvalue(), mime_type="application/pdf"
    )
    assert EMAIL in text.prompts[-1] and "No fever" in text.prompts[-1]


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("recognition", ["order", "wrapped", "crlf", "heading_only", "unavailable"])
async def test_native_heading_does_not_hide_same_page_scan(
    archived: bool, recognition: str
) -> None:
    from pypdf import PdfReader

    heading = "Synthetic discharge summary for a training exercise only."
    order = "No pneumonia. ExampleMed 50 mg daily. Review in 7 days. Not booked."
    writer = PdfWriter()
    writer.append(io.BytesIO(_text_pdf(heading)))
    picture = PdfReader(io.BytesIO(_image_pdf(_png([order]))))
    writer.pages[0].merge_page(picture.pages[0])
    output = io.BytesIO()
    writer.write(output)
    data = output.getvalue()
    if archived:
        data = _archive({"start.txt": b"Intro", "note.pdf": data, "end.txt": b"End"})
    lines = [heading, order] if recognition == "order" else [heading]
    if recognition == "crlf":
        lines = [f"{heading} \r\n{order}"]
    elif recognition == "wrapped":
        lines = [heading.replace(" for ", "  \n  for\t"), order]
    reader = None if recognition == "unavailable" else FakeOcrReader([[(s, 0.99) for s in lines]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="notes.zip" if archived else "note.pdf", data=data, mime_type=""
    )
    assert result.overview.count(heading) == 1
    if recognition in {"order", "wrapped", "crlf"}:
        assert not result.truncated and order in result.overview
        if archived:
            assert (
                result.overview.index(heading)
                < result.overview.index(order)
                < result.overview.index("end.txt")
            )
    else:
        assert result.truncated and any("scan" in w.lower() for w in result.warnings)


async def test_scan_does_not_strip_a_dose_prefix() -> None:
    from pypdf import PdfReader

    order = "ExampleMed 50 mg daily."
    writer = PdfWriter()
    writer.append(io.BytesIO(_text_pdf("ExampleMed 5")))
    writer.pages[0].merge_page(PdfReader(io.BytesIO(_image_pdf(_png([order])))).pages[0])
    output = io.BytesIO()
    writer.write(output)
    reader = FakeOcrReader([[(order, 0.99)]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="order.pdf", data=output.getvalue(), mime_type="application/pdf"
    )
    assert order in result.overview


@pytest.mark.parametrize("line,partial", [("c z -o X Q) -o O O z", True), ("No fever.", False)])
async def test_fragmented_scan_warns_about_orientation(line: str, partial: bool) -> None:
    reader = FakeOcrReader([[(line, None)]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="photo.jpg", data=sample("jpg"), mime_type="image/jpeg"
    )
    assert result.truncated is partial
    if partial:
        assert any("upright" in warning for warning in result.warnings)
    else:
        assert result.overview == line


@pytest.mark.parametrize("archived", [False, True])
async def test_scanned_orders_stay_under_the_right_subject(archived: bool) -> None:
    writer = PdfWriter()
    first = "Order: ExampleMed 5 mg daily."
    last = "Correction: ExampleMed stopped. No new order."
    for page in (
        _text_pdf("Case Alpha"),
        _image_pdf(_png([first])),
        _text_pdf("Case Beta"),
        _image_pdf(_png([last])),
    ):
        writer.append(io.BytesIO(page))
    output = io.BytesIO()
    writer.write(output)
    data = output.getvalue()
    if archived:
        data = _archive({"intro.txt": b"Archive start", "cases.pdf": data, "end.txt": b"End"})
    reader = FakeOcrReader([[(first, 0.99)], [(last, 0.99)]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="cases.zip" if archived else "cases.pdf", data=data, mime_type=""
    )
    assert not result.truncated
    assert (
        f"[Page 1] Case Alpha [Page 2] {first} [Page 3] Case Beta [Page 4] {last}"
        in result.overview
    )
    if archived:
        assert result.overview.index(last) < result.overview.index("end.txt")


async def test_long_extract_with_final_correction_is_marked_incomplete() -> None:
    note = "No fever. " + "routine observation. " * 100 + "Allergy: ExampleMed. Stop ExampleMed."
    result = await LlmDocumentSummarizer(text_model=None).summarize(
        filename="chart.txt", data=note.encode(), mime_type=""
    )
    assert result.characters_read == len(note)
    assert result.overview.startswith("No fever.")
    assert result.truncated and any("shortened" in w for w in result.warnings)
    assert result.sections[-1].summary.endswith("Allergy: ExampleMed. Stop ExampleMed.")


async def test_missing_scan_never_shifts_later_order_to_another_subject() -> None:
    writer = PdfWriter()
    for name in ("Alpha", "Beta"):
        writer.append(io.BytesIO(_text_pdf(f"Case {name}")))
        writer.append(io.BytesIO(_image_pdf(_png(["Scanned note"]))))
    data = io.BytesIO()
    writer.write(data)
    reader = FakeOcrReader([[], [("Beta order only.", 0.97)]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="cases.pdf", data=data.getvalue(), mime_type=""
    )
    assert result.truncated
    assert "[Page 2] [Unread page] [Page 3] Case Beta [Page 4] Beta order only." in result.overview


async def test_mixed_pdf_cap_before_late_scan_is_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from connect.modules.importing.infrastructure import document_text

    monkeypatch.setattr(document_text, "MAX_TEXT_CHARS", 80)
    writer = PdfWriter()
    for page in (
        _image_pdf(_png(["Early scan"])),
        _text_pdf("Native text. " * 10),
        _image_pdf(_png(["Late scan"])),
    ):
        writer.append(io.BytesIO(page))
    data = io.BytesIO()
    writer.write(data)
    reader = FakeOcrReader([[("Early scan", 0.99)], [("Late scan", 0.99)]])
    result = await LlmDocumentSummarizer(text_model=None, reader=reader).summarize(
        filename="capped.pdf", data=data.getvalue(), mime_type=""
    )
    assert result.truncated and "Early scan" in result.overview
    assert "Late scan" not in result.overview


async def test_long_delimited_extract_shows_complete_rows() -> None:
    data = b"Test,Value\n" + b"Example,1.25 mg\n" * 100
    result = await LlmDocumentSummarizer(text_model=None).summarize(
        filename="results.csv", data=data, mime_type=""
    )
    assert result.truncated and "Test,Value Example,1.25 mg" in result.overview


@pytest.mark.parametrize("invalid", [True, 42])
async def test_non_text_overview_uses_plain_extract(invalid: bool | int) -> None:
    model = _Model(text=json.dumps({"overview": invalid}))
    result = await LlmDocumentSummarizer(text_model=model).summarize(
        filename="note.txt", data=b"No pneumonia.", mime_type=""
    )
    assert result.source == "extractive" and result.overview == "No pneumonia."


@pytest.mark.parametrize(
    "fields",
    [
        {"overview": "A" * 1198 + " 50 mg daily"},
        {"entities": {"medications": ["M" * 158 + " 50 mg"]}},
        {"action_items": ["A" * 398 + " 50 mg daily"]},
        {"warnings": [f"Check {i}" for i in range(7)]},
        {"sections": [{"heading": "Note", "summary": "A" * 698 + " 50 mg daily"}]},
    ],
)
async def test_display_limits_never_silently_shorten_model_facts(
    fields: dict[str, object],
) -> None:
    model = _Model(text=json.dumps({"overview": "Synthetic note.", **fields}))
    result = await LlmDocumentSummarizer(text_model=model).summarize(
        filename="note.txt", data=b"Synthetic note.", mime_type=""
    )
    assert result.truncated and any("shortened" in w for w in result.warnings)
    assert not any(
        value.endswith(" 5")
        for value in (
            result.overview,
            *result.entities.get("medications", ()),
            *result.action_items,
            *(s.summary for s in result.sections),
        )
    )


async def test_long_scan_never_silently_loses_pages() -> None:
    frames = [Image.new("RGB", (920, 60), color=(i, 128, 255)) for i in range(6)]
    output = io.BytesIO()
    frames[0].save(output, format="TIFF", save_all=True, append_images=frames[1:])
    vision = _Model(vision=NOTE)
    result = await LlmDocumentSummarizer(text_model=None, vision_model=vision).summarize(
        filename="pages.tiff", data=output.getvalue(), mime_type="image/tiff"
    )
    assert len(vision.image_counts) == 7 or (result.truncated and result.warnings)


@pytest.mark.parametrize("missing", [True, False])
async def test_ocr_page_loss_visible_even_when_some_text_was_read(missing: bool) -> None:
    writer = PdfWriter()
    for _ in range(2):
        writer.append(io.BytesIO(_image_pdf(sample("png"))))
    data = io.BytesIO()
    writer.write(data)
    pages: list[list[tuple[str, float | None]]] = [[(NOTE, 0.97)]]
    if not missing:
        pages.append([])
    result = await LlmDocumentSummarizer(text_model=None, reader=FakeOcrReader(pages)).summarize(
        filename="two.pdf", data=data.getvalue(), mime_type="application/pdf"
    )
    assert result.truncated and NOTE in result.overview
    assert any("page" in warning.lower() for warning in result.warnings)


@pytest.mark.parametrize(
    "second", [None, [], ["X", "8)", "o", "O", "o", "-o", "U-", "Q)", "O", "z"]]
)
async def test_import_refuses_incomplete_second_page(second: list[str] | None) -> None:
    writer = PdfWriter()
    for _ in range(2):
        writer.append(io.BytesIO(_image_pdf(sample("png"))))
    data = io.BytesIO()
    writer.write(data)
    pages: list[list[tuple[str, float | None]]] = [[(line, 0.97) for line in LINES]]
    if second is not None:
        pages.append([(line, None) for line in second])
    extractor = OcrDocumentExtractor(reader=FakeOcrReader(pages), model=None)
    with pytest.raises(ValidationError, match=r"page|upright"):
        await extractor.extract(filename="two.pdf", data=data.getvalue(), mime_type="", fields=[])


async def test_unscored_ocr_needs_review_and_separates_pages() -> None:
    pages: list[list[tuple[str, float | None]]] = [
        [(line, None) for line in LINES],
        [("Company: Second Team", None), ("Email: two@office.example", None)],
    ]
    extractor = OcrDocumentExtractor(reader=FakeOcrReader(pages), model=None)
    result = await extractor.extract(filename="two.pdf", data=b"fixture", mime_type="", fields=[])
    assert set(result.uncertainties_by_row) == {1, 2}
    records = [dict(zip(result.table.headers, row, strict=True)) for row in result.table.rows]
    assert [(r["Email"], r["Company"]) for r in records] == [
        (EMAIL, "Alpine Clinic"),
        ("two@office.example", "Second Team"),
    ]


@pytest.mark.parametrize("word", [True, False])
async def test_archive_routes_embedded_scans_independently(word: bool) -> None:
    if word:
        name, content = "cards.docx", _word_scan(mixed=False)
    else:
        writer = PdfWriter()
        writer.append(io.BytesIO(sample("pdf")))
        writer.append(io.BytesIO(_image_pdf(sample("png"))))
        out = io.BytesIO()
        writer.write(out)
        name, content = "cards.pdf", out.getvalue()
    entries = await CompositeFileParser().parse(
        filename="bundle.zip", data=_archive({name: content})
    )
    scans = [(filename, data) for filename, data, tables in entries if not tables]
    assert len(scans) == 1
    filename, data = scans[0]
    assert filename.endswith(".png" if word else ".pdf")
    assert data.startswith(b"\x89PNG" if word else b"%PDF")
    if not word:
        from pypdf import PdfReader

        assert len(PdfReader(io.BytesIO(data)).pages) == 1
        assert sum(len(table.rows) for _, _, tables in entries for table in tables) == 1


async def test_mixed_scan_outage_marks_native_summary_incomplete() -> None:
    writer = PdfWriter()
    writer.append(io.BytesIO(sample("pdf")))
    writer.append(io.BytesIO(_image_pdf(sample("png"))))
    data = io.BytesIO()
    writer.write(data)
    result = await LlmDocumentSummarizer(text_model=None, vision_model=_Model(fail=True)).summarize(
        filename="two.pdf", data=data.getvalue(), mime_type="application/pdf"
    )
    assert result.truncated and EMAIL in result.overview
    assert any("could not be read" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    "filename,data", [("old.doc", b"text"), ("photo.heic", b"img"), ("empty.txt", b"")]
)
def test_unsupported_or_empty_upload_is_refused(
    api: TestClient, filename: str, data: bytes
) -> None:
    job = api.post("jobs", json={"origin": "summary_only"}).json()
    path = f"jobs/{job['id']}/files"
    response = api.post(path + "/raw", params={"filename": filename}, content=data)
    assert response.status_code == 400
    assert not api.get(path).json()["files"]


def test_locked_pdf_is_not_summarized() -> None:
    writer = PdfWriter()
    writer.append(io.BytesIO(sample("pdf")))
    writer.encrypt(str(uuid4()))
    data = io.BytesIO()
    writer.write(data)
    with pytest.raises(ValidationError, match="locked"):
        extract_text("locked.pdf", data.getvalue())


async def test_scan_only_archive_is_read() -> None:
    vision = _Model(vision=NOTE)
    result = await LlmDocumentSummarizer(text_model=None, vision_model=vision).summarize(
        filename="bundle.zip", data=_archive({"page.png": sample("png")}), mime_type=""
    )
    assert result.source == "ai" and NOTE in vision.prompts[-1]


@pytest.mark.parametrize("ext", ["json", "jsonl", "ndjson"])
async def test_structured_row_limit_is_not_silent(ext: str) -> None:
    rows = [{"Email": f"case{i}@alpine.example"} for i in range(3)]
    payload = json.dumps(rows) if ext == "json" else "\n".join(map(json.dumps, rows))
    with pytest.raises(ValidationError):
        await CompositeFileParser().parse(filename=f"list.{ext}", data=payload.encode(), max_rows=2)


async def test_job_must_not_queue_a_summary_for_import() -> None:
    from connect.modules.importing.tests.test_document_summary import _service, _upload

    repo, _, coord, _ = await _service()
    tenant = uuid4()
    job, _, _ = await _upload(coord, tenant, sample("csv"), "sample.csv")
    await repo.save_job(replace(job, origin="summary_only"))
    with pytest.raises(ConflictError):
        await coord.analyze(tenant_id=tenant, job_id=job.id, run_inline=False)


async def test_cancelled_upload_cannot_restart_or_be_summarized() -> None:
    from connect.modules.importing.tests.test_document_summary import _service, _upload

    model = _Model()
    _, _, coord, service = await _service(model)
    tenant = uuid4()
    job, record, actor = await _upload(coord, tenant, sample("csv"), "sample.csv")
    await coord.cancel(tenant_id=tenant, job_id=job.id, actor_id=actor)
    with pytest.raises(ConflictError):
        await service.summarize_file(
            tenant_id=tenant, job_id=job.id, file_id=record.id, actor_id=actor
        )
    assert not model.prompts
    with pytest.raises(ConflictError):
        await coord.analyze(tenant_id=tenant, job_id=job.id, run_inline=False)


def test_differently_shaped_files_keep_later_columns_in_review(api: TestClient) -> None:
    job = api.post("jobs", json={"entity_type": "outreach.lead"}).json()
    path = f"jobs/{job['id']}"
    for name, content in (
        ("one.csv", b"Email,First Name\nalpha@clinic.example,Alpha\n"),
        ("two.csv", b"Company,Correo,Region\nBravo,bravo@clinic.example,North\n"),
    ):
        response = api.post(f"{path}/files/raw", params={"filename": name}, content=content)
        assert response.status_code == 200
    analysis = api.post(f"{path}/analyze", json={"run_inline": True}).json()
    assert analysis["status"] == "ready_for_review"
    rows = api.get(f"{path}/rows").json()["rows"]
    assert len(rows) == 2
    bravo = next(r for r in rows if r["raw_payload"].get("Company") == "Bravo")
    assert bravo["normalized_payload"]["email"] == "bravo@clinic.example"
    assert bravo["normalized_payload"]["custom.region"] == "North"
    assert "Region" in analysis["mapping_config"]["headers"]


@pytest.mark.parametrize("condition", ["summary_only", "expired", "over_limit"])
async def test_queued_worker_does_not_stage_excluded_or_over_limit_jobs(condition: str) -> None:
    from connect.modules.importing.tests.test_document_summary import _service, _upload

    repo, store, coord, _ = await _service()
    tenant = uuid4()
    job, _, actor = await _upload(coord, tenant, sample("csv"), "one.csv", origin="wizard")
    if condition == "over_limit":
        await coord.attach_file(
            tenant_id=tenant, job_id=job.id, actor_id=actor, filename="two.csv", data=sample("csv")
        )
    elif condition == "expired":
        await repo.save_job(replace(job, retention_expires_at=utcnow() - timedelta(hours=1)))
    else:
        await repo.save_job(replace(job, origin="summary_only"))
    target = MemoryTargetAdapter()
    worker = ImportPipeline(
        repo=repo,
        store=store,
        scanner=FakeScanner(),
        parsers=CompositeFileParser(),
        targets=TargetRegistry([target]),
        max_rows=1,
    )
    result = await worker.run_analyze(tenant, job.id)
    if condition == "over_limit":
        assert result.status == "failed" and "rows" in result.error_message
    else:
        assert result.status == "uploading"
        assert (await worker.run_commit(tenant, job.id)).status == "uploading"
    assert not await repo.list_all_rows(tenant, job.id)
    assert not target.records
