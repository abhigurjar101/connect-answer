"""Tests for real local OCR (PNG/JPEG/scanned PDF) and multimodal Vision extraction."""

from __future__ import annotations

import io
import json
import sys
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw, ImageFont

from connect.integrations.documents.local_ocr import LocalVisionDocumentReader
from connect.integrations.ports import (
    LlmConversation,
    LlmMessage,
    LlmTextDelta,
    LlmToolSpec,
    LlmTurnEnd,
)
from connect.modules.importing.application.coordinator import ImportCoordinator
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import TargetRegistry
from connect.modules.importing.application.rollback import RollbackService
from connect.modules.importing.infrastructure.llm_mapper import LlmSemanticMapper
from connect.modules.importing.infrastructure.ocr_extractor import OcrDocumentExtractor
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.tests.fakes import (
    STANDARD_FIELDS,
    FakeOcrReader,
    FakeScanner,
    MemoryImportRepository,
    MemoryObjectStore,
    MemoryTargetAdapter,
    NoopDispatcher,
)


class _RecordingVisionModel:
    def __init__(self, reply_text: str) -> None:
        self._reply = reply_text
        self.received_images: list[tuple[bytes, ...]] = []

    def start(
        self,
        *,
        system: str,
        tools: list[LlmToolSpec] | tuple[LlmToolSpec, ...],
        messages: list[LlmMessage] | tuple[LlmMessage, ...],
    ) -> LlmConversation:
        del system, tools
        for m in messages:
            self.received_images.append(m.images)
        reply = self._reply

        class _Conv:
            def stream_turn(self):  # type: ignore[no-untyped-def]
                yield LlmTextDelta(text=reply)
                yield LlmTurnEnd(stop_reason="end")

            def add_tool_results(self, results):  # type: ignore[no-untyped-def]
                del results

        return _Conv()  # type: ignore[return-value]


def _make_table_png() -> bytes:
    img = Image.new("RGB", (1100, 320), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=22)
    draw.text((30, 30), "Email", fill="black", font=font)
    draw.text((380, 30), "First Name", fill="black", font=font)
    draw.text((620, 30), "Company", fill="black", font=font)
    draw.text((880, 30), "Phone", fill="black", font=font)

    draw.text((30, 95), "sarah.lee@northcare.example", fill="black", font=font)
    draw.text((380, 95), "Sarah", fill="black", font=font)
    draw.text((620, 95), "NorthCare Clinic", fill="black", font=font)
    draw.text((880, 95), "555-234-5678", fill="black", font=font)

    draw.text((30, 155), "david.park@bayhealth.example", fill="black", font=font)
    draw.text((380, 155), "David", fill="black", font=font)
    draw.text((620, 155), "Bay Health DME", fill="black", font=font)
    draw.text((880, 155), "555-987-6543", fill="black", font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_contact_card_png() -> bytes:
    img = Image.new("RGB", (900, 340), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=24)
    draw.text((40, 30), "Name: Dr. Priya Nair", fill="black", font=font)
    draw.text((40, 85), "Clinic: Pacific Sleep Care", fill="black", font=font)
    draw.text((40, 140), "Email: priya.nair@pacificsleep.example", fill="black", font=font)
    draw.text((40, 195), "Phone: 415-555-0142", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf(png_bytes: bytes) -> bytes:
    with Image.open(io.BytesIO(png_bytes)) as img:
        out = io.BytesIO()
        img.convert("RGB").save(out, format="PDF", resolution=150.0)
        return out.getvalue()


async def test_ocr_extractor_sends_rendered_png_to_vision_model() -> None:
    png_bytes = _make_table_png()
    vision_model = _RecordingVisionModel(
        reply_text=json.dumps(
            {
                "headers": ["email", "first_name", "company"],
                "rows": [
                    {
                        "values": {
                            "email": "sarah.lee@northcare.example",
                            "first_name": "Sarah",
                            "company": "NorthCare Clinic",
                        },
                        "quotes": {
                            "email": "sarah.lee@northcare.example",
                            "first_name": "Sarah",
                            "company": "NorthCare Clinic",
                        },
                        "page": 1,
                        "confidence": 0.96,
                    }
                ],
            }
        )
    )
    ocr_reader = FakeOcrReader([[("sarah.lee@northcare.example Sarah NorthCare Clinic", 0.97)]])
    extractor = OcrDocumentExtractor(reader=ocr_reader, model=vision_model)  # type: ignore[arg-type]
    result = await extractor.extract(
        filename="leads_table.png",
        data=png_bytes,
        mime_type="image/png",
        fields=STANDARD_FIELDS,
    )
    assert len(vision_model.received_images) == 1
    assert len(vision_model.received_images[0]) == 1
    assert vision_model.received_images[0][0].startswith(b"\x89PNG")
    assert result.table.rows[0] == ("sarah.lee@northcare.example", "Sarah", "NorthCare Clinic")


async def test_ocr_extractor_works_with_vision_model_alone_and_flags_review() -> None:
    png_bytes = _make_table_png()
    vision_model = _RecordingVisionModel(
        reply_text=json.dumps(
            {
                "headers": ["email", "first_name", "company"],
                "rows": [
                    {
                        "values": {
                            "email": "sarah.lee@northcare.example",
                            "first_name": "Sarah",
                            "company": "NorthCare Clinic",
                        },
                        "quotes": {
                            "email": "sarah.lee@northcare.example",
                        },
                        "page": 1,
                        "confidence": 0.95,
                    }
                ],
            }
        )
    )
    extractor = OcrDocumentExtractor(reader=None, model=vision_model)  # type: ignore[arg-type]
    result = await extractor.extract(
        filename="leads_table.png",
        data=png_bytes,
        mime_type="image/png",
        fields=STANDARD_FIELDS,
    )
    assert len(vision_model.received_images) == 1
    assert vision_model.received_images[0][0].startswith(b"\x89PNG")
    assert result.table.rows[0] == ("sarah.lee@northcare.example", "Sarah", "NorthCare Clinic")
    # Without OCR text verification, Vision-only extractions must be flagged for human review.
    assert 1 in result.uncertainties_by_row
    assert all(
        "without OCR text verification" in u.reason and u.confidence <= 0.84
        for u in result.uncertainties_by_row[1]
    )


async def test_ocr_extractor_falls_back_to_vision_when_ocr_reader_fails() -> None:
    from connect.integrations.ports import DocumentReadError

    class _FailingReader:
        def read(self, *, data: bytes, content_type: str):  # type: ignore[no-untyped-def]
            del data, content_type
            raise DocumentReadError("transient OCR outage")

    png_bytes = _make_contact_card_png()
    vision_model = _RecordingVisionModel(
        reply_text=json.dumps(
            {
                "headers": ["email", "company"],
                "rows": [
                    {
                        "values": {
                            "email": "priya.nair@pacificsleep.example",
                            "company": "Pacific Sleep Care",
                        },
                        "page": 1,
                        "confidence": 0.91,
                    }
                ],
            }
        )
    )
    extractor = OcrDocumentExtractor(reader=_FailingReader(), model=vision_model)  # type: ignore[arg-type]
    result = await extractor.extract(
        filename="card.png",
        data=png_bytes,
        mime_type="image/png",
        fields=STANDARD_FIELDS,
    )
    assert result.table.rows[0] == ("priya.nair@pacificsleep.example", "Pacific Sleep Care")
    assert 1 in result.uncertainties_by_row


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision OCR runs on macOS")
async def test_local_apple_vision_ocr_reads_png_table_and_scanned_pdf_end_to_end() -> None:
    reader = LocalVisionDocumentReader()
    assert reader.available

    tenant_id = uuid4()
    repo = MemoryImportRepository()
    store = MemoryObjectStore()
    adapter = MemoryTargetAdapter()
    targets = TargetRegistry([adapter])
    pipeline = ImportPipeline(
        repo=repo,
        store=store,
        scanner=FakeScanner(),
        parsers=CompositeFileParser(),
        targets=targets,
        semantic_mapper=LlmSemanticMapper(None),
        ocr_extractor=OcrDocumentExtractor(reader=reader, model=None),
    )
    coord = ImportCoordinator(
        repo=repo,
        store=store,
        targets=targets,
        dispatcher=NoopDispatcher(),
        pipeline=pipeline,
        rollback=RollbackService(repo=repo, targets=targets),
    )

    # 1. PNG Table Image
    job1 = await coord.create_job(
        tenant_id=tenant_id, entity_type="outreach.lead", actor_id=uuid4()
    )
    await coord.attach_file(
        tenant_id=tenant_id,
        job_id=job1.id,
        actor_id=job1.created_by,
        filename="referrals_table.png",
        data=_make_table_png(),
        mime_type="image/png",
    )
    analyzed1 = await coord.analyze(tenant_id=tenant_id, job_id=job1.id, run_inline=True)
    assert analyzed1.status == "ready_for_review"
    rows1, total1 = await coord.list_rows(tenant_id, job1.id)
    assert total1 == 2
    emails1 = {r.normalized_payload.get("email") for r in rows1}
    assert emails1 == {"sarah.lee@northcare.example", "david.park@bayhealth.example"}
    assert any(r.normalized_payload.get("company") == "NorthCare Clinic" for r in rows1)

    # 2. Scanned PDF (image-only PDF)
    job2 = await coord.create_job(
        tenant_id=tenant_id, entity_type="outreach.lead", actor_id=uuid4()
    )
    await coord.attach_file(
        tenant_id=tenant_id,
        job_id=job2.id,
        actor_id=job2.created_by,
        filename="scanned_card.pdf",
        data=_make_scanned_pdf(_make_contact_card_png()),
        mime_type="application/pdf",
    )
    analyzed2 = await coord.analyze(tenant_id=tenant_id, job_id=job2.id, run_inline=True)
    assert analyzed2.status == "ready_for_review"
    rows2, total2 = await coord.list_rows(tenant_id, job2.id)
    assert total2 == 1
    assert rows2[0].normalized_payload.get("email") == "priya.nair@pacificsleep.example"
    assert rows2[0].normalized_payload.get("company") == "Pacific Sleep Care"
