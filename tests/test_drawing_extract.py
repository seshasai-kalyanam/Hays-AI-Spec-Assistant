"""Tests for deterministic drawing extraction (utils.drawing_extract)."""

from pathlib import Path

import pymupdf
import pytest

from utils.drawing_extract import (
    count_fixtures_by_room,
    extract_document,
    extract_room_fixtures,
    extract_rooms,
)

SAMPLE_PDF = Path(__file__).resolve().parent.parent / "25092-GRB-CC(count per room test).pdf"


def _synthetic_page() -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((100, 100), "L8", fontsize=8)
    page.insert_text((100, 110), "2E41-a", fontsize=8)
    page.insert_text((200, 100), "L8", fontsize=8)
    page.insert_text((200, 110), "2E41-a", fontsize=8)
    page.insert_text((300, 100), "L45", fontsize=8)
    page.insert_text((300, 110), "2E41-b", fontsize=8)
    page.insert_text((400, 300), "MEETING ROOM 208B", fontsize=8)
    page.insert_text((420, 312), "2E41", fontsize=8)
    return page


def test_room_fixture_pairing_counts_by_type():
    rows = extract_room_fixtures(_synthetic_page(), 1)
    counts = {(c["fixture_type"]): c["count"] for c in count_fixtures_by_room(rows)}
    assert counts == {"L8": 2, "L45": 1}


def test_room_name_is_read_from_the_line_above():
    rooms = extract_rooms(_synthetic_page(), 1)
    assert [(r["room_number"], r["room_name"]) for r in rooms] == [("2E41", "MEETING ROOM 208B")]


@pytest.mark.skipif(not SAMPLE_PDF.exists(), reason="sample drawing not present")
def test_sample_drawing_room_2e41_lighting_counts():
    result = extract_document(SAMPLE_PDF.read_bytes())
    counts = {
        c["fixture_type"]: c["count"]
        for c in count_fixtures_by_room(result["fixtures"])
        if c["room_number"] == "2E41"
    }
    assert counts == {"L8": 6, "L45": 3}
    names = {r["room_number"]: r["room_name"] for r in result["rooms"]}
    assert names["2E41"] == "MEETING ROOM 208B"
    assert result["sheets"][2]["sheet_type"] == "legend"
