"""Offline Windows import reader: only synthetic images, no configured services."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw, ImageFont

from connect.composition.importing.wiring import build_document_reader
from connect.integrations.documents import windows_ocr
from connect.integrations.documents.local_ocr import LocalVisionDocumentReader
from connect.integrations.ports import DocumentReadError
from connect.platform.config.settings import Settings


def _jpeg(angle: int) -> bytes:
    image = Image.new("RGB", (1200, 480), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 46)
    draw.text((72, 54), "Synthetic order", fill="black", font=font)
    draw.text((72, 136), "Deliver 50 boxes", fill="black", font=font)
    buffer = io.BytesIO()
    image.rotate(angle, expand=True).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows.Media.Ocr runs on Windows")
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_windows_recognizes_print_without_tesseract(angle: int) -> None:
    with patch("shutil.which", return_value=None):
        reader = build_document_reader(Settings.model_construct(env="local"))
        assert isinstance(reader, LocalVisionDocumentReader)
        result = reader.read(data=_jpeg(angle), content_type="image/jpeg")
    (page,) = result.pages
    assert page.number == 1
    assert [line.text.casefold() for line in page.lines] == ["synthetic order", "deliver 50 boxes"]
    for line in page.lines:
        assert line.confidence is None
        assert 0 < line.box.left < line.box.right < 1
        assert 0 < line.box.top < line.box.bottom < 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows.Media.Ocr runs on Windows")
def test_windows_preserves_blank_pages_and_recovers_each_frame_separately() -> None:
    buffer = io.BytesIO()
    with Image.open(io.BytesIO(_jpeg(0))) as first, Image.open(io.BytesIO(_jpeg(90))) as last:
        blank = Image.new("RGB", first.size, "white")
        first.save(buffer, "TIFF", save_all=True, append_images=[blank, last])
    result = LocalVisionDocumentReader().read(data=buffer.getvalue(), content_type="image/tiff")
    assert [page.number for page in result.pages] == [1, 2, 3]
    assert [len(page.lines) for page in result.pages] == [2, 0, 2]
    assert result.pages[2].lines[1].text.casefold() == "deliver 50 boxes"


@pytest.mark.parametrize("env", ["dev", "stage", "prod"])
def test_no_local_probe_outside_local(env: str) -> None:
    with patch.object(sys, "platform", "win32"), patch.object(windows_ocr, "available") as probe:
        assert build_document_reader(Settings.model_construct(env=env)) is None
    probe.assert_not_called()


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_no_windows_probe_elsewhere(platform: str) -> None:
    with (
        patch.object(sys, "platform", platform),
        patch("shutil.which", return_value=None),
        patch.object(windows_ocr, "available") as probe,
    ):
        assert not LocalVisionDocumentReader().available
    probe.assert_not_called()


def test_windows_timeout_is_a_content_free_read_error(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (900, 600), "white").save(buffer, "PNG")
    timeout = subprocess.TimeoutExpired("synthetic", 1, output=b"synthetic page contents")
    with (
        patch.object(sys, "platform", "win32"),
        patch.dict(os.environ, SYSTEMROOT=str(tmp_path)),
        patch.object(windows_ocr, "available", return_value=True),
        patch("subprocess.run", side_effect=timeout) as run,
        pytest.raises(DocumentReadError, match="Windows OCR") as failure,
    ):
        LocalVisionDocumentReader().read(data=buffer.getvalue(), content_type="image/png")
    assert "synthetic" not in str(failure.value)
    assert 0 < run.call_args.kwargs["timeout"] <= 90


def test_windows_bounds_input_and_decoded_pixels_before_recognition() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (50, 10), "white").save(buffer, "PNG")
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(windows_ocr, "available", return_value=True),
        patch.object(windows_ocr, "MAX_PIXELS", 499),
        patch.object(windows_ocr, "MAX_INPUT_BYTES", len(buffer.getvalue())),
        patch("subprocess.run") as run,
    ):
        reader = LocalVisionDocumentReader()
        with pytest.raises(DocumentReadError, match="document is too large"):
            reader.read(data=buffer.getvalue() + b"x", content_type="image/png")
        with pytest.raises(DocumentReadError, match="Image is too large"):
            reader.read(data=buffer.getvalue(), content_type="image/png")
    run.assert_not_called()


def test_windows_bounds_rendered_bytes_before_recognition() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (50, 10), "white").save(buffer, "PNG")
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(windows_ocr, "available", return_value=True),
        patch.object(windows_ocr, "MAX_PNG_BYTES", 32),
        patch.object(windows_ocr, "recognize") as recognize,
        pytest.raises(DocumentReadError, match="too large"),
    ):
        LocalVisionDocumentReader().read(data=buffer.getvalue(), content_type="image/png")
    recognize.assert_not_called()
