"""Vision classification of candidate symbols against the drawing's own legend."""

from __future__ import annotations

import base64
import io
import json
from typing import Any

import pymupdf
from PIL import Image, ImageDraw

from utils import drawing_geometry as geometry
from utils.drawing_cost import record_usage, usage_from_response
from utils.openai_client import _create_response

LEGEND_COLUMNS = 4
LEGEND_ROWS = 3
LEGEND_ZOOM = 1.5
TILE_SIZE = 120
SHEET_COLUMNS = 6
BATCH_SIZE = 36
GROUPS = ["Power", "Lighting", "Communications", "Fire Alarm", "Equipment", "Other"]
MOUNTINGS = ["Wall", "Ceiling", "In Floor", "Poke Thru", "Not Applicable"]
NAMED_MOUNTINGS = ("In Floor", "Poke Thru")
SHEET_LABELS = {"power_plan": "power plan", "lighting_plan": "lighting plan", "plan": "plan"}

INSTRUCTIONS = """
You identify symbols on electrical construction drawings using the project's own legend.

Images: first the legend sheet (cut into tiles, left to right then top to bottom), then one
numbered contact sheet. Each numbered tile on the contact sheet is a zoomed crop of one candidate
symbol from a plan, centered on it. Nearby text read from the plan is given as a hint.

For every tile decide:
- is_device: true for a real device symbol (receptacle, floor box, junction box, switch,
  sensor, exit sign, emergency lighting controller, thermostat, camera, and similar).
  false for arrowheads, wire or leader fragments, text pieces, dimension marks, grid bubbles,
  hatch, door swings, equipment tag bubbles, and anything that is not a device.
- category: the legend ROW name for that symbol (title case, singular, at most 5 words, for
  example "Duplex Receptacle", "Junction Box"), without the mounting. Keynote tags such as E224
  or modifier tags are extra text on a device, not a different device: name the device by its
  legend row. Use "Not A Device" when is_device is false. Use "Unidentified Device" only when the
  tile is clearly a complete device symbol but no legend row matches it.
- mounting: the legend is a matrix of device rows by mounting columns (Ceiling, Wall, In Floor,
  Poke Thru). Give the column where the matching glyph sits. Floor boxes and poke-thru devices
  are "Poke Thru" or "In Floor". Use "Not Applicable" for non-devices or when no column fits.
- group: the legend section it belongs to: Power, Lighting, Communications, Fire Alarm,
  Equipment, or Other. Emergency lighting controllers, exit signs, and lighting switches are Lighting.
Keynote text such as E224 or EQ-32 never changes the device type: classify by the glyph (a plain
circle with one line is a Simplex Receptacle, with two lines a Duplex Receptacle). A small square
containing the letter E, usually beside a lighting circuit tag, is an emergency lighting
controller: category "Emergency Controller", group Lighting. A circle with an X inside is an exit
sign: category "Exit Sign", group Lighting, unless the legend names it differently.
Luminaires (light fixtures) are counted separately from their text tags, so outlines, strips and
rectangles that are parts of a luminaire are NOT devices. Pieces of walls, ducts, hatch, arrows,
curved wires and circuit-home-run marks are NOT devices either. A device symbol is a complete,
closed, self-contained glyph. Match the tile to the legend glyph by shape, not by the text hint
alone. Answer every tile.
""".strip()

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["symbols"],
    "properties": {
        "symbols": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["index", "is_device", "category", "group", "mounting"],
                "properties": {
                    "index": {"type": "integer"},
                    "is_device": {"type": "boolean"},
                    "category": {"type": "string"},
                    "group": {"type": "string", "enum": GROUPS},
                    "mounting": {"type": "string", "enum": MOUNTINGS},
                },
            },
        }
    },
}


def _png_data_url(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def find_legend_page(sheets: list[dict[str, Any]]) -> int | None:
    for sheet in sheets:
        if sheet["sheet_type"] == "legend":
            return sheet["page_number"]
    return None


LEGEND_DEVICE_WORDS = frozenset({
    "RECEPTACLE", "DUPLEX", "SIMPLEX", "JUNCTION", "POKE", "SPECIAL", "SWITCH", "EXIT", "FLOOR",
    "LUMINAIRE", "SENSOR", "EMERGENCY", "TELEPHONE", "GFCI", "DIMMER", "CONTROLLER",
})
LEGEND_TILE_PT = 520.0
LEGEND_TILE_ZOOM = 1.6
LEGEND_MAX_TILES = 12
LEGEND_SIDE_REACH = 450.0
LEGEND_GLYPH_PAD = 150.0
LEGEND_TEXT_REACH = 260.0


def _symbol_legend_region(page: pymupdf.Page) -> pymupdf.Rect | None:
    """Area of the legend sheet holding device symbols, found from the SYMBOLS heading and device words."""
    words = page.get_text("words")
    headings = [w for w in words if w[4].upper().strip(":") == "SYMBOLS"]
    if not headings:
        return None
    anchor = max(headings, key=lambda w: w[3] - w[1])
    hits = [
        pymupdf.Rect(w[:4]) for w in words
        if w[4].upper().strip(":,.") in LEGEND_DEVICE_WORDS
        and abs((w[0] + w[2]) / 2 - (anchor[0] + anchor[2]) / 2) <= LEGEND_SIDE_REACH
        and w[1] > anchor[3]
    ]
    if not hits:
        return None
    region = pymupdf.Rect(hits[0])
    for rect in hits[1:]:
        region |= rect
    return pymupdf.Rect(
        region.x0 - LEGEND_GLYPH_PAD, anchor[3] + 5, region.x1 + LEGEND_TEXT_REACH, region.y1 + 40
    ) & geometry.page_bounds(page)


def legend_tiles(doc: pymupdf.Document, page_number: int) -> list[Image.Image]:
    """The device-symbol part of the legend sheet as readable tiles (whole sheet grid as a fallback)."""
    page = doc[page_number - 1]
    region = _symbol_legend_region(page)
    if region is None:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(LEGEND_ZOOM, LEGEND_ZOOM), alpha=False)
        full = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        tile_w, tile_h = full.width // LEGEND_COLUMNS, full.height // LEGEND_ROWS
        return [
            full.crop((c * tile_w, r * tile_h, (c + 1) * tile_w, (r + 1) * tile_h))
            for r in range(LEGEND_ROWS)
            for c in range(LEGEND_COLUMNS)
        ]
    columns = max(1, int(-(-region.width // LEGEND_TILE_PT)))
    rows = max(1, int(-(-region.height // LEGEND_TILE_PT)))
    step_w, step_h = region.width / columns, region.height / rows
    tiles = [
        geometry.render_clip(
            page,
            pymupdf.Rect(
                region.x0 + c * step_w, region.y0 + r * step_h,
                region.x0 + (c + 1) * step_w, region.y0 + (r + 1) * step_h,
            ),
            LEGEND_TILE_ZOOM,
        )
        for r in range(rows)
        for c in range(columns)
    ]
    return tiles[:LEGEND_MAX_TILES]


def symbol_sheet(doc: pymupdf.Document, exemplars: list[dict[str, Any]]) -> Image.Image:
    """Numbered grid of zoomed symbol crops."""
    rows = max(1, (len(exemplars) + SHEET_COLUMNS - 1) // SHEET_COLUMNS)
    row_h = TILE_SIZE + 14
    sheet = Image.new("RGB", (SHEET_COLUMNS * TILE_SIZE, rows * row_h), "white")
    draw = ImageDraw.Draw(sheet)
    for index, item in enumerate(exemplars):
        page = doc[item["page_number"] - 1]
        box = pymupdf.Rect(item["x0"], item["y0"], item["x1"], item["y1"])
        side = max(box.width, box.height, 8.0) + 10.0
        cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
        clip = pymupdf.Rect(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
        crop = geometry.render_clip(page, clip, TILE_SIZE / side).resize((TILE_SIZE, TILE_SIZE))
        col, row = index % SHEET_COLUMNS, index // SHEET_COLUMNS
        sheet.paste(crop, (col * TILE_SIZE, row * row_h + 14))
        draw.rectangle([col * TILE_SIZE, row * row_h, (col + 1) * TILE_SIZE - 1, (row + 1) * row_h - 1], outline=(190, 190, 190))
        draw.text((col * TILE_SIZE + 3, row * row_h + 1), str(index), fill=(200, 0, 0))
    return sheet


def _hint_text(exemplars: list[dict[str, Any]], page_types: dict[int, str]) -> str:
    lines = []
    for index, item in enumerate(exemplars):
        sheet = SHEET_LABELS.get(page_types.get(item["page_number"], ""), "plan")
        lines.append(f"Tile {index}: on a {sheet}; nearby text: '{item['tag'] or '-'}'; occurs {item['instances']} times")
    return "\n".join(lines)


def classify_batch(
    client: Any,
    model: str,
    document_id: str,
    legend: list[Image.Image],
    doc: pymupdf.Document,
    exemplars: list[dict[str, Any]],
    page_types: dict[int, str],
) -> list[dict[str, Any]]:
    """Ask the model to classify one batch of symbol exemplars; returns verdicts keyed by signature."""
    content: list[dict[str, Any]] = [{"type": "input_text", "text": "Legend sheet tiles:"}]
    content += [{"type": "input_image", "image_url": _png_data_url(t), "detail": "high"} for t in legend]
    content.append({"type": "input_text", "text": "Contact sheet of candidate symbols:"})
    content.append({"type": "input_image", "image_url": _png_data_url(symbol_sheet(doc, exemplars)), "detail": "high"})
    content.append({"type": "input_text", "text": _hint_text(exemplars, page_types)})
    response = _create_response(
        client,
        reasoning_effort="low",
        model=model,
        instructions=INSTRUCTIONS,
        input=[{"role": "user", "content": content}],
        text={"format": {"type": "json_schema", "name": "symbol_classes", "schema": RESPONSE_SCHEMA, "strict": True}},
    )
    record_usage(document_id, "symbol_classification", model, usage_from_response(response))
    verdicts = {v["index"]: v for v in json.loads(response.output_text or "{}").get("symbols", [])}
    results = []
    for index, item in enumerate(exemplars):
        verdict = verdicts.get(index)
        is_device = bool(verdict and verdict["is_device"])
        category = (verdict["category"].strip() if verdict and is_device else "Not A Device") or "Unidentified Device"
        if is_device and verdict["mounting"] in NAMED_MOUNTINGS:
            category = f"{verdict['mounting']} ({category})"
        results.append({
            "signature": item["signature"],
            "is_device": is_device,
            "category": category,
            "group_name": verdict["group"] if verdict and is_device else "",
            "tag": item["tag"],
            "instances": item["instances"],
        })
    return results
