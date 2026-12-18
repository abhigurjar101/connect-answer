"""Local OCR document reader using native platform engines and PDFium/Pillow.

Provides an out-of-the-box `DocumentReader` implementation without requiring cloud
Document Intelligence credentials, returning normalized bounding boxes and per-line
confidence when available.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image, ImageOps, ImageSequence

from connect.integrations.documents import windows_ocr
from connect.integrations.ports import (
    DocumentReader,
    DocumentReadError,
    DocumentText,
    PageBox,
    PageContent,
    PageLine,
)

_MAX_RENDER_PAGES = 12
_TARGET_WIDTH = 1800
_PDFIUM_LOCK = threading.Lock()
_COMPILE_LOCK = threading.Lock()

_SWIFT_OCR_SOURCE = r"""
import Foundation
import Vision
import ImageIO

struct LineOut: Codable {
    let text: String
    let confidence: Float
    let left: Double
    let top: Double
    let right: Double
    let bottom: Double
}

struct PageOut: Codable {
    let page: Int
    let lines: [LineOut]
}

func recognizePage(path: String, pageNum: Int) -> PageOut {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let cgImage = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        return PageOut(page: pageNum, lines: [])
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([request])
    } catch {
        return PageOut(page: pageNum, lines: [])
    }
    let observations = request.results ?? []
    var lines: [LineOut] = []
    lines.reserveCapacity(observations.count)
    for obs in observations {
        guard let candidate = obs.topCandidates(1).first else { continue }
        let box = obs.boundingBox
        let left = max(0.0, min(1.0, Double(box.origin.x)))
        let right = max(left, min(1.0, Double(box.origin.x + box.size.width)))
        let top = max(0.0, min(1.0, Double(1.0 - box.origin.y - box.size.height)))
        let bottom = max(top, min(1.0, Double(1.0 - box.origin.y)))
        lines.append(LineOut(
            text: candidate.string,
            confidence: candidate.confidence,
            left: left,
            top: top,
            right: right,
            bottom: bottom
        ))
    }
    lines.sort {
        if abs($0.top - $1.top) > 0.012 {
            return $0.top < $1.top
        }
        return $0.left < $1.left
    }
    return PageOut(page: pageNum, lines: lines)
}

var results: [PageOut] = []
let args = Array(CommandLine.arguments.dropFirst())
for (idx, path) in args.enumerated() {
    results.append(recognizePage(path: path, pageNum: idx + 1))
}
let encoder = JSONEncoder()
if let data = try? encoder.encode(results),
   let str = String(data: data, encoding: .utf8) {
    print(str)
} else {
    print("[]")
}
"""


def _looks_like_pdf(data: bytes, content_type: str, filename: str) -> bool:
    ct = content_type.split(";")[0].strip().lower()
    if ct == "application/pdf" or filename.lower().endswith(".pdf"):
        return True
    return data.lstrip()[:5] == b"%PDF-"


def render_document_pages_png(
    data: bytes,
    *,
    content_type: str = "",
    filename: str = "",
    max_pages: int = _MAX_RENDER_PAGES,
    max_page_pixels: int | None = None,
) -> list[bytes]:
    """Render an image or PDF into upright RGB PNG pages suitable for OCR and Vision models."""
    if not data:
        raise DocumentReadError("The uploaded file is empty.")

    pages: list[bytes] = []
    if _looks_like_pdf(data, content_type, filename):
        with _PDFIUM_LOCK:
            try:
                doc = pdfium.PdfDocument(data)
            except Exception as exc:
                raise DocumentReadError("Could not open PDF for OCR rendering.") from exc
            try:
                count = min(len(doc), max_pages)
                for idx in range(count):
                    page = doc[idx]
                    pts_w = page.get_width() or 612.0
                    scale = max(1.5, min(3.0, _TARGET_WIDTH / pts_w))
                    if max_page_pixels and pts_w * page.get_height() * scale**2 > max_page_pixels:
                        raise DocumentReadError("PDF page is too large for OCR.")
                    pil = page.render(scale=scale).to_pil().convert("RGB")  # pyright: ignore[reportArgumentType]
                    out = io.BytesIO()
                    pil.save(out, format="PNG", optimize=True)
                    pages.append(out.getvalue())
            finally:
                doc.close()
        return pages

    try:
        with Image.open(io.BytesIO(data)) as img:
            for idx, frame in enumerate(ImageSequence.Iterator(img)):
                if idx >= max_pages:
                    break
                if max_page_pixels and frame.width * frame.height > max_page_pixels:
                    raise DocumentReadError("Image is too large for OCR.")
                upright = ImageOps.exif_transpose(frame.copy())
                if upright.mode not in ("RGB", "L") or upright.mode == "L":
                    upright = upright.convert("RGB")
                # Upscale small screenshots/cards gently so Vision OCR reads tiny text cleanly.
                if upright.width < 900:
                    ratio = min(2.0, 1200.0 / max(1, upright.width))
                    if (
                        max_page_pixels
                        and upright.width * upright.height * ratio**2 > max_page_pixels
                    ):
                        ratio = 1.0
                    upright = upright.resize(
                        (round(upright.width * ratio), round(upright.height * ratio)),
                        Image.Resampling.LANCZOS,
                    )
                elif upright.width > 2400:
                    ratio = 2400.0 / upright.width
                    upright = upright.resize(
                        (2400, max(1, round(upright.height * ratio))),
                        Image.Resampling.LANCZOS,
                    )
                out = io.BytesIO()
                upright.save(out, format="PNG", optimize=True)
                pages.append(out.getvalue())
    except DocumentReadError:
        raise
    except Exception as exc:
        raise DocumentReadError("Could not open image for OCR rendering.") from exc
    return pages


def _ensure_apple_vision_binary(cache_dir: Path) -> Path | None:
    if sys.platform != "darwin":
        return None
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None
    digest = hashlib.sha256(_SWIFT_OCR_SOURCE.encode("utf-8")).hexdigest()[:12]
    bin_path = cache_dir / f"apple-vision-ocr-{digest}"
    if bin_path.exists() and os.access(bin_path, os.X_OK):
        return bin_path
    with _COMPILE_LOCK:
        if bin_path.exists() and os.access(bin_path, os.X_OK):
            return bin_path
        cache_dir.mkdir(parents=True, exist_ok=True)
        src_path = cache_dir / f"apple-vision-ocr-{digest}.swift"
        src_path.write_text(_SWIFT_OCR_SOURCE, encoding="utf-8")
        tmp_bin = cache_dir / f"apple-vision-ocr-{digest}.tmp"
        proc = subprocess.run(
            [swiftc, "-O", str(src_path), "-o", str(tmp_bin)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not tmp_bin.exists():
            return None
        tmp_bin.replace(bin_path)
        return bin_path


def _ocr_with_apple_vision(png_pages: list[bytes], cache_dir: Path) -> DocumentText | None:
    bin_path = _ensure_apple_vision_binary(cache_dir)
    if bin_path is None:
        return None

    with tempfile.TemporaryDirectory(prefix="connect-ocr-") as tmp_dir:
        paths: list[str] = []
        for idx, page_bytes in enumerate(png_pages, start=1):
            p = Path(tmp_dir) / f"page_{idx}.png"
            p.write_bytes(page_bytes)
            paths.append(str(p))

        proc = subprocess.run(
            [str(bin_path), *paths],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if proc.returncode != 0:
            raise DocumentReadError("Apple Vision OCR failed to process the document.")
        try:
            payload = json.loads(proc.stdout or "[]")
        except ValueError as exc:
            raise DocumentReadError("Apple Vision OCR returned invalid output.") from exc

    pages: list[PageContent] = []
    for page_obj in payload:
        page_num = int(page_obj.get("page", len(pages) + 1))
        lines: list[PageLine] = []
        for line_obj in page_obj.get("lines", []):
            text = str(line_obj.get("text", "")).strip()
            if not text:
                continue
            conf_raw = line_obj.get("confidence")
            conf = float(conf_raw) if isinstance(conf_raw, (int, float)) else None
            box = PageBox(
                left=float(line_obj.get("left", 0.0)),
                top=float(line_obj.get("top", 0.0)),
                right=float(line_obj.get("right", 1.0)),
                bottom=float(line_obj.get("bottom", 1.0)),
            )
            lines.append(PageLine(text=text, box=box, confidence=conf))
        pages.append(PageContent(number=page_num, lines=tuple(lines)))
    return DocumentText(pages=tuple(pages))


def _ocr_with_pytesseract(png_pages: list[bytes]) -> DocumentText | None:
    try:
        import pytesseract  # type: ignore[import-not-found]
    except ImportError:
        return None
    if not shutil.which("tesseract"):
        return None

    pages: list[PageContent] = []
    for idx, page_bytes in enumerate(png_pages, start=1):
        with Image.open(io.BytesIO(page_bytes)) as img:
            w, h = img.size
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        lines_map: dict[tuple[int, int, int], list[tuple[str, float, int, int, int, int]]] = {}
        n = len(data.get("text", []))
        for i in range(n):
            word = str(data["text"][i]).strip()
            if not word:
                continue
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            conf = max(0.0, min(1.0, float(data["conf"][i]) / 100.0))
            left = int(data["left"][i])
            top = int(data["top"][i])
            right = left + int(data["width"][i])
            bottom = top + int(data["height"][i])
            lines_map.setdefault(key, []).append((word, conf, left, top, right, bottom))
        page_lines: list[PageLine] = []
        for words in lines_map.values():
            text = " ".join(item[0] for item in words)
            conf = min(item[1] for item in words)
            box = PageBox(
                left=min(item[2] for item in words) / max(1, w),
                top=min(item[3] for item in words) / max(1, h),
                right=max(item[4] for item in words) / max(1, w),
                bottom=max(item[5] for item in words) / max(1, h),
            )
            page_lines.append(PageLine(text=text, box=box, confidence=conf))
        pages.append(PageContent(number=idx, lines=tuple(page_lines)))
    return DocumentText(pages=tuple(pages))


class LocalVisionDocumentReader:
    """Offline OCR backed by Apple Vision, Windows.Media.Ocr or Tesseract."""

    def __init__(
        self, *, cache_dir: Path | None = None, max_pages: int = _MAX_RENDER_PAGES
    ) -> None:
        self._cache_dir = cache_dir or Path(".local/bin")
        self._max_pages = max_pages

    @property
    def available(self) -> bool:
        return bool(
            (sys.platform == "darwin" and shutil.which("swiftc"))
            or (sys.platform == "win32" and windows_ocr.available())
            or shutil.which("tesseract")
        )

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        windows = sys.platform == "win32" and windows_ocr.available()
        if windows and len(data) > windows_ocr.MAX_INPUT_BYTES:
            raise DocumentReadError("Windows OCR document is too large.")
        png_pages = render_document_pages_png(
            data,
            content_type=content_type,
            max_pages=min(self._max_pages, _MAX_RENDER_PAGES) if windows else self._max_pages,
            max_page_pixels=windows_ocr.MAX_PIXELS if windows else None,
        )
        if not png_pages:
            return DocumentText(pages=())
        if windows:
            # Reject oversized rendered pages before the PowerShell OCR process starts.
            rendered = 4 + sum(4 + len(page) for page in png_pages)
            if rendered > windows_ocr.MAX_PNG_BYTES:
                raise DocumentReadError("Windows OCR rendered document is too large.")
            return windows_ocr.recognize(png_pages)

        result = _ocr_with_apple_vision(png_pages, self._cache_dir)
        if result is not None:
            return result

        tess = _ocr_with_pytesseract(png_pages)
        if tess is not None:
            return tess

        raise DocumentReadError("No local OCR engine is available on this host.")


class CompositeDocumentReader:
    """Tries primary cloud OCR (e.g. Azure) when configured, else local Vision OCR."""

    def __init__(self, *readers: DocumentReader | None) -> None:
        self._readers = [r for r in readers if r is not None]

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        last_exc: Exception | None = None
        for reader in self._readers:
            try:
                return reader.read(data=data, content_type=content_type)
            except Exception as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise DocumentReadError("No OCR document reader is configured.")
