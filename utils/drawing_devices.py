"""Per-room device detection on plan sheets: room regions plus candidate symbols."""

from __future__ import annotations

from typing import Any, Callable

import pymupdf

from utils import drawing_geometry as geometry
from utils.drawing_extract import open_pdf

PLAN_SHEET_TYPES = {"lighting_plan", "power_plan", "plan"}
HULL_MARGIN = 45.0
LABEL_PAD = 6.0


def _label_points(rooms: list[dict[str, Any]], page_number: int) -> dict[str, list[tuple[float, float]]]:
    points: dict[str, list[tuple[float, float]]] = {}
    for room in rooms:
        if room["page_number"] == page_number:
            points.setdefault(room["room_number"], []).append((room["x"], room["y"]))
    return points


def _fixture_hulls(fixtures: list[dict[str, Any]], page_number: int) -> dict[str, pymupdf.Rect]:
    hulls: dict[str, pymupdf.Rect] = {}
    for fixture in fixtures:
        if fixture["page_number"] != page_number:
            continue
        box = pymupdf.Rect(fixture["x0"], fixture["y0"], fixture["x1"], fixture["y1"])
        hulls[fixture["room_number"]] = hulls[fixture["room_number"]] | box if fixture["room_number"] in hulls else box
    return hulls


def compute_regions(
    drawings: list[dict[str, Any]],
    sheet_type: str,
    labels: dict[str, list[tuple[float, float]]],
    hulls: dict[str, pymupdf.Rect],
) -> list[dict[str, Any]]:
    """Room rectangles for one plan page: fixture hull on lighting plans, wall rays elsewhere."""
    horizontal, vertical = geometry.collect_axis_segments(drawings)
    regions: list[dict[str, Any]] = []
    for room_number, points in labels.items():
        hull = hulls.get(room_number) if sheet_type == "lighting_plan" else None
        if hull is not None:
            box = pymupdf.Rect(hull)
            for x, y in points:
                box |= pymupdf.Rect(x - LABEL_PAD, y - LABEL_PAD, x + LABEL_PAD, y + LABEL_PAD)
            rect = pymupdf.Rect(box.x0 - HULL_MARGIN, box.y0 - HULL_MARGIN, box.x1 + HULL_MARGIN, box.y1 + HULL_MARGIN)
            method = "fixture_hull"
        else:
            rect = geometry.ray_region(horizontal, vertical, points)
            method = "walls"
        if rect is not None:
            regions.append({"room_number": room_number, "rect": rect, "method": method})
    return regions


def _assign_room(candidate: dict[str, Any], regions: list[dict[str, Any]]) -> str | None:
    rect = candidate["rect"]
    center = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    containing = [r for r in regions if r["rect"].contains(center)]
    if not containing:
        return None
    return min(containing, key=lambda r: r["rect"].width * r["rect"].height)["room_number"]


def analyze_plans(
    data: bytes,
    extraction: dict[str, Any],
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Room regions and candidate device symbols for every plan page."""
    doc = open_pdf(data)
    plan_pages = [s for s in extraction["sheets"] if s["sheet_type"] in PLAN_SHEET_TYPES]
    regions: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for done, sheet in enumerate(plan_pages, start=1):
        page_number = sheet["page_number"]
        page = doc[page_number - 1]
        drawings = page.get_drawings()
        page_regions = compute_regions(
            drawings,
            sheet["sheet_type"],
            _label_points(extraction["rooms"], page_number),
            _fixture_hulls(extraction["fixtures"], page_number),
        )
        words = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")]
        area = None
        for region in page_regions:
            area = region["rect"] if area is None else area | region["rect"]
        found = geometry.find_symbol_candidates(drawings, area, words) if area is not None else []
        for candidate in found:
            candidate["page_number"] = page_number
            candidate["room_number"] = _assign_room(candidate, page_regions)
        for region in page_regions:
            region["page_number"] = page_number
        regions.extend(page_regions)
        candidates.extend(c for c in found if c["room_number"])
        if on_progress:
            on_progress(done, len(plan_pages))
    return {"regions": regions, "candidates": candidates}
