"""On-demand citation images. Bytes stay in memory and are not stored."""

from __future__ import annotations

import io

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from utils.pdf_highlight import COORDINATE_SYSTEM

MAX_EVIDENCE_PAGES = 24
_SCALE = 1.5


def render_page_png(pdf_bytes: bytes, page_number: int, boxes: list[dict] | None = None) -> bytes:
    """Render one original PDF page, with highlight rectangles when coordinates exist."""
    document = pdfium.PdfDocument(pdf_bytes)
    page = None
    bitmap = None
    try:
        if page_number < 1 or page_number > len(document):
            raise ValueError("Page is outside this PDF.")
        page = document[page_number - 1]
        bitmap = page.render(scale=_SCALE)
        image = bitmap.to_pil().convert("RGBA")
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        for box in boxes or []:
            if int(box.get("page") or page_number) != page_number:
                continue
            if box.get("coordinate_system") not in (None, COORDINATE_SYSTEM):
                continue
            left = float(box["x"]) * _SCALE
            top = float(box["y"]) * _SCALE
            right = left + float(box["width"]) * _SCALE
            bottom = top + float(box["height"]) * _SCALE
            color = (110, 210, 110, 110) if box.get("kind") == "support" else (255, 214, 0, 120)
            draw.rectangle((left, top, right, bottom), fill=color)
        composed = Image.alpha_composite(image, overlay).convert("RGB")
        buffer = io.BytesIO()
        composed.save(buffer, format="PNG")
        return buffer.getvalue()
    finally:
        if bitmap is not None:
            bitmap.close()
        if page is not None:
            page.close()
        document.close()
