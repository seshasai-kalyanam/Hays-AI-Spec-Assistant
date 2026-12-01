"""Evidence images: the drawing region for a room with the counted devices highlighted."""

from __future__ import annotations

from typing import Any

import pymupdf
from PIL import Image

from utils import drawing_geometry as geometry

MAX_EVIDENCE_PIXELS = 1300
MAX_ZOOM = 2.4
CLIP_MARGIN = 14.0
MIN_HALF_BOX = 7.0
DEVICE_COLOR = (230, 20, 20)
REGION_COLOR = (0, 150, 60)


def _union(rects: list[pymupdf.Rect]) -> pymupdf.Rect:
    box = pymupdf.Rect(rects[0])
    for rect in rects[1:]:
        box |= rect
    return box


def _device_box(row: dict[str, Any]) -> pymupdf.Rect:
    box = pymupdf.Rect(row["x0"], row["y0"], row["x1"], row["y1"])
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    half_w, half_h = max(box.width / 2, MIN_HALF_BOX), max(box.height / 2, MIN_HALF_BOX)
    return pymupdf.Rect(cx - half_w, cy - half_h, cx + half_w, cy + half_h)


def render_evidence(
    pdf_bytes: bytes,
    entry: dict[str, Any],
    regions: list[dict[str, Any]],
    devices: list[dict[str, Any]],
) -> Image.Image | None:
    """Image of one room on one sheet with every device of the entry's category boxed and numbered."""
    room, page_number, category = entry["room_number"], entry["page_number"], entry["category"]
    matches = [
        d for d in devices
        if d["room_number"] == room and d["page_number"] == page_number and d["category"] == category
    ]
    if not matches:
        return None
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    page = doc[page_number - 1]
    boxes = [_device_box(d) for d in matches]
    room_rects = [
        pymupdf.Rect(r["x0"], r["y0"], r["x1"], r["y1"])
        for r in regions if r["room_number"] == room and r["page_number"] == page_number
    ]
    focus = _union(room_rects + boxes) if room_rects else _union(boxes) + (-60, -60, 60, 60)
    clip = pymupdf.Rect(
        focus.x0 - CLIP_MARGIN, focus.y0 - CLIP_MARGIN, focus.x1 + CLIP_MARGIN, focus.y1 + CLIP_MARGIN
    ) & geometry.page_bounds(page)
    view = pymupdf.Rect(clip) * page.rotation_matrix
    view.normalize()
    zoom = min(MAX_ZOOM, MAX_EVIDENCE_PIXELS / max(view.width, view.height, 1.0))
    highlights = [{"rect": r, "color": REGION_COLOR, "label": None} for r in room_rects]
    highlights += [
        {"rect": box, "color": DEVICE_COLOR, "label": str(number)}
        for number, box in enumerate(boxes, start=1)
    ]
    return geometry.render_clip(page, clip, zoom, highlights)
