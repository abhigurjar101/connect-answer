"""Page pictures and page edits on small synthetic files, the picture request to Azure
OpenAI, and which second reading the host wires in."""

import base64
import io
import json

import httpx
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from connect.composition.intake.wiring import build_outside
from connect.integrations.documents.azure import AzureDocumentReader
from connect.integrations.documents.pages import DocumentPages
from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
from connect.integrations.ports import DocumentReadError, LlmError, LlmMessage, PageBox
from connect.modules.intake.infrastructure.model_reader import ModelFieldReader, PageImageReader
from connect.modules.intake.infrastructure.simulators import LabelReader
from connect.platform.config.settings import Settings

PDF = "application/pdf"
PAGES = DocumentPages()


def _blank_pdf(*sizes: tuple[int, int]) -> bytes:
    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width, height)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _picture(kind: str, size: tuple[int, int] = (200, 300), **save: object) -> bytes:
    out = io.BytesIO()
    Image.new("L", size, 255).save(out, kind, **save)
    return out.getvalue()


def _size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


def test_a_pdf_page_is_drawn_at_the_width_asked_for_and_turns_with_its_rotation() -> None:
    data = _blank_pdf((612, 792), (612, 792))
    assert PAGES.count(data, PDF) == 2
    assert _size(PAGES.render(data, PDF, 1, width=306)) == (306, 396)
    turned = PAGES.rotate(data, PDF, page=2, degrees=-90)
    assert (turned.content_type, turned.page_count) == (PDF, 2)
    assert _size(PAGES.render(turned.data, PDF, 2, width=396)) == (396, 306)
    assert PdfReader(io.BytesIO(turned.data)).pages[1].rotation == 270


def test_pictures_of_each_kind_are_counted_and_drawn() -> None:
    assert PAGES.count(_picture("PNG"), "image/png") == 1
    assert _size(PAGES.render(_picture("JPEG"), "image/jpeg", 1, width=100)) == (100, 150)
    frames = [Image.new("L", (204, 98), 255) for _ in range(3)]
    out = io.BytesIO()
    frames[0].save(out, "TIFF", save_all=True, append_images=frames[1:], dpi=(204, 98))
    tiff = out.getvalue()
    assert PAGES.count(tiff, "image/tiff") == 3
    # A fax scanned at 204 by 98 dots is stretched down to look as printed.
    assert _size(PAGES.render(tiff, "image/tiff", 2, width=204)) == (204, 204)


def test_edits_make_a_new_pdf_and_leave_the_file_they_came_from_alone() -> None:
    data = _blank_pdf((612, 792), (612, 792), (612, 792))
    before = bytes(data)
    assert PAGES.remove(data, PDF, pages=[2]).page_count == 2
    assert PAGES.keep(data, PDF, pages=[1, 3]).page_count == 2
    joined = PAGES.append(data, PDF, other=_picture("PNG"), other_type="image/png")
    assert joined.page_count == 4
    assert data == before


def test_a_redacted_area_is_black_in_the_new_page() -> None:
    data = _blank_pdf((612, 792))
    done = PAGES.redact(data, PDF, page=1, boxes=[PageBox(0.25, 0.25, 0.75, 0.5)])
    picture = Image.open(io.BytesIO(PAGES.render(done.data, PDF, 1, width=200))).convert("L")
    assert picture.getpixel((100, 70)) == 0  # Inside the area.
    assert picture.getpixel((10, 10)) == 255  # Outside it.
    # The page is now a picture, with no words on it.
    assert (PdfReader(io.BytesIO(done.data)).pages[0].extract_text() or "") == ""


def test_what_cannot_be_opened_says_so() -> None:
    with pytest.raises(DocumentReadError):
        PAGES.count(b"not a pdf", PDF)
    with pytest.raises(DocumentReadError):
        PAGES.count(b"Patient: synthetic", "text/plain")
    with pytest.raises(DocumentReadError):
        PAGES.render(_blank_pdf((612, 792)), PDF, 2, width=100)
    with pytest.raises(DocumentReadError):
        PAGES.rotate(_blank_pdf((612, 792)), PDF, page=1, degrees=45)
    with pytest.raises(DocumentReadError):
        PAGES.remove(_blank_pdf((612, 792)), PDF, pages=[1])


def test_azure_openai_is_sent_pictures_as_image_parts_after_the_text() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
        )

    model = AzureOpenAiLanguageModel(
        endpoint="https://acme.openai.azure.com/",
        api_key="azure-secret-key-1234567890",
        deployment="gpt-4o",
        client=httpx.Client(transport=httpx.MockTransport(respond)),
    )
    picture = _picture("PNG")
    conversation = model.start(
        system="Read.", tools=[], messages=[LlmMessage("user", "Pages 1.", images=(picture,))]
    )
    list(conversation.stream_turn())
    body = json.loads(seen[0].content)
    assert body["messages"][1] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "Pages 1."},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/png;base64," + base64.b64encode(picture).decode(),
                    "detail": "high",
                },
            },
        ],
    }
    # A message without pictures keeps the plain shape.
    plain = model.start(system="Read.", tools=[], messages=[LlmMessage("user", "Hi")])
    list(plain.stream_turn())
    assert json.loads(seen[1].content)["messages"][1] == {"role": "user", "content": "Hi"}


def test_pictures_are_never_sent_to_anthropic() -> None:
    model = AnthropicLanguageModel(api_key="sk-test-not-real", model="claude-test")
    with pytest.raises(LlmError):
        model.start(system="Read.", tools=[], messages=[LlmMessage("user", "x", images=(b"p",))])


def _settings(**changes: str) -> Settings:
    values = {
        "intake_document_reader_endpoint": "",
        "intake_document_reader_key": "",
        "azure_openai_endpoint": "",
        "azure_openai_api_key": "",
        "azure_openai_deployment": "",
    }
    values.update(changes)
    return Settings(_env_file=None, env="dev", **values)  # type: ignore[call-arg]


def test_with_the_document_reader_and_the_model_the_second_reading_looks_at_the_pages() -> None:
    outside = build_outside(
        _settings(
            intake_document_reader_endpoint="https://reader.cognitiveservices.azure.com",
            intake_document_reader_key="reader-key-not-real",
            azure_openai_endpoint="https://acme.openai.azure.com",
            azure_openai_api_key="azure-key-not-real",
            azure_openai_deployment="gpt-4o",
        )
    )
    assert isinstance(outside.first, ModelFieldReader)
    assert isinstance(outside.second, PageImageReader)
    assert outside.second_reads_words is False
    assert isinstance(outside.pages, DocumentPages) and outside.editor is outside.pages


def test_without_the_model_the_second_reading_stays_rules_on_the_words() -> None:
    outside = build_outside(
        _settings(
            intake_document_reader_endpoint="https://reader.cognitiveservices.azure.com",
            intake_document_reader_key="reader-key-not-real",
        )
    )
    assert isinstance(outside.second, LabelReader)
    assert outside.second_reads_words is True
    # Page pictures need no account, so they are there with nothing connected.
    nothing = build_outside(_settings())
    assert nothing.second is None and nothing.pages is not None


def test_the_host_turns_the_barcodes_add_on_on_only_with_the_platform_setting() -> None:
    reader = {
        "intake_document_reader_endpoint": "https://reader.cognitiveservices.azure.com",
        "intake_document_reader_key": "reader-key-not-real",
    }
    off = build_outside(_settings(**reader))
    assert isinstance(off.words, AzureDocumentReader) and off.words.barcodes is False
    assert _settings().intake_document_reader_barcodes is False
    values = {**reader, "intake_document_reader_barcodes": True}
    on = build_outside(Settings(_env_file=None, env="dev", **values))  # type: ignore[call-arg]
    assert isinstance(on.words, AzureDocumentReader) and on.words.barcodes is True
