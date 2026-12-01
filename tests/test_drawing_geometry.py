"""Tests for plan geometry (utils.drawing_geometry) and cost estimates (utils.drawing_cost)."""

import pymupdf
import pytest

from utils.drawing_cost import estimate_cost
from utils.drawing_geometry import find_symbol_candidates, ray_region, render_clip


def test_ray_region_stops_at_the_nearest_long_strokes():
    horizontal = [(100.0, 0.0, 500.0), (300.0, 0.0, 500.0)]
    vertical = [(50.0, 0.0, 400.0), (450.0, 0.0, 400.0)]
    region = ray_region(horizontal, vertical, [(250.0, 200.0)])
    assert [round(v) for v in region] == [50, 100, 450, 300]


def _page_with_symbols() -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    for x in (50, 150):
        page.draw_circle((x, 100), 4, color=(0, 0, 0), width=0.9)
        page.draw_line((x - 4, 100), (x + 4, 100), color=(0, 0, 0), width=0.9)
    page.draw_line((20, 250), (380, 250), color=(0, 0, 0), width=1.0)
    return page


def test_symbol_candidates_group_strokes_and_skip_long_wires():
    page = _page_with_symbols()
    found = find_symbol_candidates(page.get_drawings(), pymupdf.Rect(0, 0, 400, 300), [])
    assert len(found) == 2
    assert found[0]["signature"] == found[1]["signature"]


def test_render_clip_draws_highlight_boxes():
    page = _page_with_symbols()
    clip = pymupdf.Rect(30, 80, 170, 120)
    plain = render_clip(page, clip, 2.0)
    marked = render_clip(page, clip, 2.0, [{"rect": (46, 96, 54, 104), "color": (255, 0, 0), "label": "1"}])
    assert plain.size == marked.size
    assert plain.tobytes() != marked.tobytes()


def test_estimate_cost_uses_cached_and_long_context_rates():
    assert estimate_cost("gpt-6.1-sol", 200_000, 0, 100_000) == pytest.approx(1.4)
    assert estimate_cost("gpt-6.1-sol", 200_000, 100_000, 0) == pytest.approx(0.21)
    assert estimate_cost("gpt-6.1-sol", 300_000, 0, 0) == pytest.approx(1.2)
    assert estimate_cost("unknown-model", 1000, 0, 1000) == 0.0
