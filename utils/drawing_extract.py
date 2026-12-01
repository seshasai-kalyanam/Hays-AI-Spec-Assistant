"""Deterministic extraction from vector construction-drawing PDFs (PyMuPDF).

Stage 1 of Review Drawing: sheets, room labels, and room-tagged fixtures such
as ``L8`` / ``2E41-a``. Everything here is plain code (no models), so counts are
exact and repeatable.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable

import pymupdf

ROOM_NUMBER_RE = re.compile(r"^\d[A-Z]{1,3}\d{0,3}$")
ROOM_SUFFIX_RE = re.compile(r"^(\d[A-Z]{1,3}\d{0,3})-([a-z])$")
FIXTURE_TYPE_RE = re.compile(r"^[A-Z]{1,2}\d{0,3}[A-Z]?$")
SHEET_NUMBER_RE = re.compile(r"^[A-Z]{1,3}\d+-\d+(?:\.\d+)?[A-Z]{0,3}(?:-[A-Z]{1,3})?$")

TITLE_BLOCK_STRIP = 0.80
MIN_TITLE_SPAN_SIZE = 15.0
MAX_TAG_PAIR_DISTANCE = 24.0
MAX_ROOM_NAME_DY = 24.0
MAX_ROOM_NAME_DX = 80.0
MIN_PLAN_ROOMS = 5
NON_NAME_TEXT = frozenset({"GFCI", "GFI", "WP", "AFCI", "EM", "NL", "UPS"})

SHEET_TYPES = (
    "legend",
    "lighting_plan",
    "power_plan",
    "lighting_schedule",
    "panel_schedule",
    "schedule",
    "plan",
    "other",
)


def open_pdf(data: bytes) -> pymupdf.Document:
    """Open PDF bytes."""
    return pymupdf.open(stream=data, filetype="pdf")


def _center(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def _page_lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Text lines with bbox, center, and unit text direction (rotated labels included)."""
    lines: list[dict[str, Any]] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                bbox = tuple(line["bbox"])
                cx, cy = _center(bbox)
                lines.append(
                    {"text": text, "bbox": bbox, "cx": cx, "cy": cy, "dir": tuple(line["dir"])}
                )
    return lines


def find_sheet_number(page: pymupdf.Page) -> str:
    """Largest title-block text matching a sheet number (for example E0-0.0-CS)."""
    spans: list[tuple[float, float, str]] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                text = span["text"].strip()
                x0, y0 = span["bbox"][0], span["bbox"][1]
                if text and x0 > page.rect.width * TITLE_BLOCK_STRIP and span["size"] >= MIN_TITLE_SPAN_SIZE:
                    spans.append((span["size"], y0, text))
    for _size, _y, text in sorted(spans, reverse=True):
        if SHEET_NUMBER_RE.match(text):
            return text
    return ""


def classify_sheet(text: str, room_count: int) -> str:
    """Sheet type from page text keywords."""
    upper = text.upper()
    if "ABBREVIATIONS" in upper and "SYMBOLS" in upper:
        return "legend"
    if room_count >= MIN_PLAN_ROOMS and "PLAN" in upper:
        if "REFLECTED CEILING" in upper or "LIGHTING PLAN" in upper:
            return "lighting_plan"
        if "POWER PLAN" in upper or "ELECTRICAL AREA PLAN" in upper or "ELECTRICAL PLAN" in upper:
            return "power_plan"
        return "plan"
    if "FIXTURE SCHEDULE" in upper or "LUMINAIRE SCHEDULE" in upper:
        return "lighting_schedule"
    if "PANEL" in upper and "SCHEDULE" in upper:
        return "panel_schedule"
    if "SCHEDULE" in upper:
        return "schedule"
    return "other"


def extract_rooms(page: pymupdf.Page, page_number: int) -> list[dict[str, Any]]:
    """Room number labels with the room name printed directly above them."""
    lines = _page_lines(page)
    seen: set[str] = set()
    rooms: list[dict[str, Any]] = []
    for line in lines:
        text = line["text"]
        if not ROOM_NUMBER_RE.match(text) or text in seen:
            continue
        seen.add(text)
        rooms.append(
            {
                "page_number": page_number,
                "room_number": text,
                "room_name": _room_name_above(lines, line),
                "x": round(line["cx"], 1),
                "y": round(line["cy"], 1),
            }
        )
    return rooms


def _is_room_name_text(text: str) -> bool:
    return (
        bool(re.search(r"[A-Za-z]{3}", text))
        and ":" not in text
        and text.upper() not in NON_NAME_TEXT
        and not ROOM_NUMBER_RE.match(text)
    )


def _room_name_above(lines: list[dict[str, Any]], room_line: dict[str, Any]) -> str:
    """Name printed above a room number, following the label's own text direction."""
    parts: list[str] = []
    ref = room_line
    for _ in range(2):
        dx, dy = ref["dir"]
        up = (dy, -dx)
        best: tuple[float, dict[str, Any]] | None = None
        for cand in lines:
            if not _is_room_name_text(cand["text"]):
                continue
            if cand["dir"][0] * dx + cand["dir"][1] * dy < 0.9:
                continue
            vx, vy = cand["cx"] - ref["cx"], cand["cy"] - ref["cy"]
            rise = vx * up[0] + vy * up[1]
            lateral = abs(vx * dx + vy * dy)
            if 2 < rise < MAX_ROOM_NAME_DY and lateral < MAX_ROOM_NAME_DX:
                score = rise + 0.6 * lateral
                if best is None or score < best[0]:
                    best = (score, cand)
        if best is None:
            break
        parts.insert(0, best[1]["text"])
        ref = best[1]
    return " ".join(parts)


def extract_room_fixtures(page: pymupdf.Page, page_number: int) -> list[dict[str, Any]]:
    """Pair each room-suffix tag (2E41-a) with the nearest fixture type word (L8)."""
    words = page.get_text("words")
    suffixes: list[tuple[int, re.Match[str]]] = []
    types: list[int] = []
    for index, word in enumerate(words):
        text = word[4]
        match = ROOM_SUFFIX_RE.match(text)
        if match:
            suffixes.append((index, match))
        elif FIXTURE_TYPE_RE.match(text) and not ROOM_NUMBER_RE.match(text):
            types.append(index)

    pairs: list[tuple[float, int, int]] = []
    for s_index, _match in suffixes:
        sx, sy = _center(words[s_index][:4])
        for t_index in types:
            tx, ty = _center(words[t_index][:4])
            distance = math.hypot(sx - tx, sy - ty)
            if distance <= MAX_TAG_PAIR_DISTANCE:
                pairs.append((distance, s_index, t_index))
    pairs.sort()

    used_suffix: set[int] = set()
    used_type: set[int] = set()
    suffix_lookup = dict(suffixes)
    rows: list[dict[str, Any]] = []
    for _distance, s_index, t_index in pairs:
        if s_index in used_suffix or t_index in used_type:
            continue
        used_suffix.add(s_index)
        used_type.add(t_index)
        match = suffix_lookup[s_index]
        s_box, t_box = words[s_index][:4], words[t_index][:4]
        rows.append(
            {
                "page_number": page_number,
                "fixture_type": words[t_index][4],
                "room_number": match.group(1),
                "circuit_suffix": match.group(2),
                "x0": round(min(s_box[0], t_box[0]), 1),
                "y0": round(min(s_box[1], t_box[1]), 1),
                "x1": round(max(s_box[2], t_box[2]), 1),
                "y1": round(max(s_box[3], t_box[3]), 1),
            }
        )
    return rows


def count_fixtures_by_room(fixtures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Counts of fixture types per room number."""
    counts = Counter((row["room_number"], row["fixture_type"]) for row in fixtures)
    return [
        {"room_number": room, "fixture_type": fixture, "count": count}
        for (room, fixture), count in sorted(counts.items())
    ]


def extract_document(
    data: bytes, on_progress: Callable[[int, int], None] | None = None
) -> dict[str, Any]:
    """Sheets, rooms, and room-tagged fixtures for every page of a PDF."""
    doc = open_pdf(data)
    sheets: list[dict[str, Any]] = []
    rooms: list[dict[str, Any]] = []
    fixtures: list[dict[str, Any]] = []
    total = doc.page_count
    for index, page in enumerate(doc):
        page_number = index + 1
        page_rooms = extract_rooms(page, page_number)
        page_text = page.get_text("text")
        sheets.append(
            {
                "page_number": page_number,
                "sheet_number": find_sheet_number(page),
                "sheet_type": classify_sheet(page_text, len(page_rooms)),
                "width_pt": round(page.rect.width, 1),
                "height_pt": round(page.rect.height, 1),
                "word_count": len(page_text.split()),
            }
        )
        rooms.extend(page_rooms)
        if page_rooms:
            fixtures.extend(extract_room_fixtures(page, page_number))
        if on_progress:
            on_progress(page_number, total)
    _fill_missing_room_names(rooms)
    return {"page_count": total, "sheets": sheets, "rooms": rooms, "fixtures": fixtures}


def _fill_missing_room_names(rooms: list[dict[str, Any]]) -> None:
    """A room named on one sheet keeps that name on every other sheet."""
    names = {r["room_number"]: r["room_name"] for r in rooms if r["room_name"]}
    for room in rooms:
        if not room["room_name"]:
            room["room_name"] = names.get(room["room_number"], "")
