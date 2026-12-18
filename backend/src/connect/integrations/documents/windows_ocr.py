"""Offline Windows.Media.Ocr bridge for the local document reader.

Windows PowerShell provides the WinRT projection without an extra package. The
command is fixed; length-prefixed PNGs and UTF-8 results travel only over pipes.
"""

from __future__ import annotations

import functools
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    PageBox,
    PageContent,
    PageLine,
)

MAX_INPUT_BYTES = 50_000_000
MAX_PIXELS = 20_000_000
MAX_PNG_BYTES = 64 * 1024 * 1024

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$ocrType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$engine = $ocrType::TryCreateFromUserProfileLanguages()
if (!$engine) { exit 1 }
$convert = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function AwaitResult($operation, [type]$result) {
    $task = $convert.MakeGenericMethod($result).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
function ReadPage($decoder) {
    $transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
    $limit = [Windows.Media.Ocr.OcrEngine]::MaxImageDimension
    $scale = [Math]::Min(1.0, $limit / [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight))
    $transform.ScaledWidth = [Math]::Max(1, [int]($scale * $decoder.PixelWidth))
    $transform.ScaledHeight = [Math]::Max(1, [int]($scale * $decoder.PixelHeight))
    $bestScore = -1
    foreach ($rotation in 'None','Clockwise90Degrees','Clockwise270Degrees','Clockwise180Degrees') {
        $transform.Rotation = $rotation
        $operation = $decoder.GetSoftwareBitmapAsync(
            [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
            [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore, $transform,
            [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation,
            [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
        $bitmap = AwaitResult $operation ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $ocr = AwaitResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            # Sideways print often yields just punctuation and isolated glyphs.
            # Prefer whole words or numbers over fragments, never report this as confidence.
            $score = $length = 0
            foreach ($line in $ocr.Lines) {
                $length += $line.Text.Length
                foreach ($word in [regex]::Matches($line.Text, '\b(?:\p{L}{3,}|\d{3,})\b')) {
                    $score += $word.Length
                }
            }
            if ($score -gt $bestScore) {
                $bestScore = $score
                $best = $ocr
                $width = $bitmap.PixelWidth
                $height = $bitmap.PixelHeight
            }
            if ($rotation -eq 'None' -and $score -ge 5 -and $score -ge 0.65 * $length) { break }
        } finally { $bitmap.Dispose() }
    }
    $lines = foreach ($line in $best.Lines) {
        $left = $width; $top = $height; $right = $bottom = 0.0
        foreach ($word in $line.Words) {
            $rect = $word.BoundingRect
            $left = [Math]::Min($left, $rect.X)
            $top = [Math]::Min($top, $rect.Y)
            $right = [Math]::Max($right, $rect.X + $rect.Width)
            $bottom = [Math]::Max($bottom, $rect.Y + $rect.Height)
        }
        @{text=$line.Text; left=$left/$width; top=$top/$height;
          right=$right/$width; bottom=$bottom/$height}
    }
    @{lines=@($lines)}
}
$reader = [IO.BinaryReader]::new([Console]::OpenStandardInput())
$count = $reader.ReadInt32()
$pages = for ($i=0; $i -lt $count; $i++) {
    $png = $reader.ReadBytes($reader.ReadInt32())
    $memory = [IO.MemoryStream]::new($png)
    $stream = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
    try {
        $op = [Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)
        ReadPage (AwaitResult $op ([Windows.Graphics.Imaging.BitmapDecoder]))
    } finally { $stream.Dispose() }
}
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::Write((ConvertTo-Json -Compress -Depth 5 -InputObject @($pages)))
"""


def _run(pages: list[bytes], *, timeout: int) -> bytes:
    root = Path(os.environ.get("SYSTEMROOT", ""))
    if sys.platform != "win32" or not root.is_absolute():
        raise DocumentReadError("Windows OCR is unavailable.")
    executable = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    payload = io.BytesIO()
    payload.write(len(pages).to_bytes(4, "little"))
    for page in pages:
        if payload.tell() + len(page) + 4 > MAX_PNG_BYTES:
            raise DocumentReadError("Windows OCR rendered document is too large.")
        payload.write(len(page).to_bytes(4, "little"))
        payload.write(page)
    try:
        proc = subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            input=payload.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        raise DocumentReadError("Windows OCR could not read the document.") from None
    return proc.stdout


@functools.cache
def available() -> bool:
    """Probe the user's installed OCR languages once, without a document."""
    try:
        return _run([], timeout=10) == b"[]"
    except DocumentReadError:
        return False


def recognize(pages: list[bytes]) -> DocumentText:
    """Report line boxes in the upright page frame. Windows does not score lines."""
    raw = _run(pages, timeout=60)
    try:
        result = json.loads(raw)
        if not isinstance(result, list) or len(result) != len(pages):
            raise ValueError
        output: list[PageContent] = []
        for number, page in enumerate(result, 1):
            lines: list[PageLine] = []
            for line in page["lines"]:
                text = line["text"].strip()
                if text:
                    box = PageBox(line["left"], line["top"], line["right"], line["bottom"])
                    lines.append(PageLine(text=text, box=box, confidence=None))
            output.append(PageContent(number=number, lines=tuple(lines)))
    except ValueError, KeyError, TypeError, AttributeError:
        raise DocumentReadError("Windows OCR returned invalid output.") from None
    return DocumentText(pages=tuple(output))
