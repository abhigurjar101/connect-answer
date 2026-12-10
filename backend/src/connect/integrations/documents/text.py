"""The words already in a file, page by page, for the documents search index: a PDF's text
layer read with pypdf (BSD licensed), or a text file as one page. A scanned page has no
text layer and gives an empty string; Intake's document reader reads a fax's pages.
Nothing here calls a service.
"""

from __future__ import annotations

import io

from pypdf import PdfReader

MAX_PAGES = 500


class PdfTextLayer:
    """Implements the documents module's `TextLayer`."""

    def pages(self, data: bytes, content_type: str) -> list[str]:
        kind = content_type.split(";")[0].strip().lower()
        if kind == "text/plain":
            return [data.decode("utf-8", errors="replace")]
        if kind != "application/pdf":
            return []
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                return []
            return [(page.extract_text() or "") for page in reader.pages[:MAX_PAGES]]
        except Exception:  # pypdf raises many kinds for a damaged file.
            return []
