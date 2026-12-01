"""Vector geometry for plan sheets: wall mask, room regions, symbol candidates.

All coordinates are PyMuPDF page coordinates before page rotation (the same space
`page.get_text("words")` and `page.get_drawings()` use). Use `render_clip` to draw them.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Iterable

import numpy as np
import pymupdf
from PIL import Image, ImageDraw

MASK_SCALE = 0.5
MIN_WALL_PATH_SPAN = 30.0
ARCH_GRAY_MIN = 0.28
ARCH_GRAY_MAX = 0.75
MIN_ARCH_WIDTH = 0.3
WALL_DILATE = 1
MAX_REGION_FRACTION = 0.08
MIN_REGION_AREA_PT = 900.0
SYMBOL_MIN_SPAN = 3.0
SYMBOL_MAX_SPAN = 26.0
SYMBOL_JOIN_GAP = 0.6
SYMBOL_PART_MAX_SPAN = 14.0


def page_bounds(page: pymupdf.Page) -> pymupdf.Rect:
    """Page rectangle in the unrotated coordinate space used by text and drawing extraction."""
    bounds = pymupdf.Rect(page.rect) * page.derotation_matrix
    bounds.normalize()
    return bounds


def _is_gray(color: Iterable[float] | None) -> bool:
    if not color or len(color) < 3:
        return False
    r, g, b = color[:3]
    if max(r, g, b) - min(r, g, b) > 0.05:
        return False
    return ARCH_GRAY_MIN <= r <= ARCH_GRAY_MAX


def _item_points(item: tuple) -> list[tuple[float, float]]:
    kind = item[0]
    if kind == "l":
        return [(item[1].x, item[1].y), (item[2].x, item[2].y)]
    if kind == "c":
        return [(p.x, p.y) for p in item[1:5]]
    if kind == "re":
        r = item[1]
        return [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1), (r.x0, r.y0)]
    if kind == "qu":
        q = item[1]
        return [(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y), (q.ul.x, q.ul.y)]
    return []


def build_wall_mask(page: pymupdf.Page, drawings: list[dict[str, Any]] | None = None) -> np.ndarray:
    """Rasterize architectural strokes (gray, not tiny symbols) into a boolean mask."""
    drawings = drawings if drawings is not None else page.get_drawings()
    rect = page_bounds(page)
    width = int(rect.width * MASK_SCALE) + 2
    height = int(rect.height * MASK_SCALE) + 2
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    for path in drawings:
        if not _is_gray(path.get("color")):
            continue
        stroke = path.get("width") or 0.0
        box = path["rect"]
        if stroke < MIN_ARCH_WIDTH or max(box.width, box.height) < MIN_WALL_PATH_SPAN:
            continue
        pixel_width = max(1, int(round(stroke * MASK_SCALE)))
        for item in path["items"]:
            points = [(x * MASK_SCALE, y * MASK_SCALE) for x, y in _item_points(item)]
            if len(points) >= 2:
                draw.line(points, fill=255, width=pixel_width)
    mask = np.asarray(image) > 0
    for _ in range(WALL_DILATE):
        padded = np.pad(mask, 1)
        mask = (
            padded[1:-1, 1:-1] | padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
        )
    return mask


def flood_region(mask: np.ndarray, x: float, y: float) -> tuple[pymupdf.Rect, int] | None:
    """Flood-fill from a point; return (bbox in page coordinates, area in pt²) or None on leak."""
    height, width = mask.shape
    sx, sy = int(x * MASK_SCALE), int(y * MASK_SCALE)
    if not (0 <= sx < width and 0 <= sy < height):
        return None
    seed = None
    for radius in range(0, 6):
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                px, py = sx + dx, sy + dy
                if 0 <= px < width and 0 <= py < height and not mask[py, px]:
                    seed = (px, py)
                    break
            if seed:
                break
        if seed:
            break
    if seed is None:
        return None
    limit = int(width * height * MAX_REGION_FRACTION)
    seen = np.zeros_like(mask, dtype=bool)
    seen[seed[1], seed[0]] = True
    queue = deque([seed])
    count = 0
    min_x = max_x = seed[0]
    min_y = max_y = seed[1]
    while queue:
        cx, cy = queue.popleft()
        count += 1
        if count > limit:
            return None
        min_x, max_x = min(min_x, cx), max(max_x, cx)
        min_y, max_y = min(min_y, cy), max(max_y, cy)
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < width and 0 <= ny < height and not mask[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                queue.append((nx, ny))
    area = count / (MASK_SCALE * MASK_SCALE)
    if area < MIN_REGION_AREA_PT:
        return None
    box = pymupdf.Rect(min_x / MASK_SCALE, min_y / MASK_SCALE, (max_x + 1) / MASK_SCALE, (max_y + 1) / MASK_SCALE)
    return box, int(area)


def room_region(mask: np.ndarray, labels: list[tuple[float, float]]) -> pymupdf.Rect | None:
    """Union of flood regions from each label position of one room on one page."""
    union: pymupdf.Rect | None = None
    for x, y in labels:
        found = flood_region(mask, x, y)
        if found is None:
            continue
        box = found[0]
        union = box if union is None else union | box
    return union


LIGHT_GRAY = 0.78
MIN_LINE_WIDTH = 0.2
MIN_WALL_LENGTH = 60.0
WALL_MERGE_GAP = 50.0
WALL_BUCKET = 2.0
RAY_OFFSETS = (-60.0, -30.0, 0.0, 30.0, 60.0)
RAY_DEFAULT_DISTANCE = 220.0
RAY_MIN_DISTANCE = 20.0


def _is_light(color: Iterable[float]) -> bool:
    return min(color[:3]) >= LIGHT_GRAY


def collect_axis_segments(drawings: list[dict[str, Any]]) -> tuple[list[tuple], list[tuple]]:
    """Merged long horizontal (y, x0, x1) and vertical (x, y0, y1) strokes (walls, partitions, match lines)."""
    raw_h: list[tuple[float, float, float]] = []
    raw_v: list[tuple[float, float, float]] = []

    def add(p: Any, q: Any) -> None:
        if abs(p.y - q.y) < 0.4 and abs(p.x - q.x) >= 4:
            raw_h.append(((p.y + q.y) / 2, min(p.x, q.x), max(p.x, q.x)))
        elif abs(p.x - q.x) < 0.4 and abs(p.y - q.y) >= 4:
            raw_v.append(((p.x + q.x) / 2, min(p.y, q.y), max(p.y, q.y)))

    for path in drawings:
        color = path.get("color")
        if color is None or _is_light(color) or (path.get("width") or 0.0) < MIN_LINE_WIDTH:
            continue
        for item in path["items"]:
            if item[0] == "l":
                add(item[1], item[2])
            elif item[0] == "re":
                r = item[1]
                if max(r.width, r.height) >= 30:
                    add(pymupdf.Point(r.x0, r.y0), pymupdf.Point(r.x1, r.y0))
                    add(pymupdf.Point(r.x0, r.y1), pymupdf.Point(r.x1, r.y1))
                    add(pymupdf.Point(r.x0, r.y0), pymupdf.Point(r.x0, r.y1))
                    add(pymupdf.Point(r.x1, r.y0), pymupdf.Point(r.x1, r.y1))
    return _merge_segments(raw_h), _merge_segments(raw_v)


def _merge_segments(raw: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    buckets: dict[int, list[tuple[float, float, float]]] = {}
    for coord, a0, a1 in raw:
        buckets.setdefault(int(round(coord / WALL_BUCKET)), []).append((coord, a0, a1))
    merged: list[tuple[float, float, float]] = []
    for items in buckets.values():
        items.sort(key=lambda s: s[1])
        coord, start, end = items[0]
        coords = [coord]
        for c, a0, a1 in items[1:]:
            if a0 <= end + WALL_MERGE_GAP:
                end = max(end, a1)
                coords.append(c)
            else:
                if end - start >= MIN_WALL_LENGTH:
                    merged.append((sum(coords) / len(coords), start, end))
                start, end, coords = a0, a1, [c]
        if end - start >= MIN_WALL_LENGTH:
            merged.append((sum(coords) / len(coords), start, end))
    return merged


def _ray_hit(segments: list[tuple], along: float, across: float, step: int) -> float | None:
    """Nearest segment coordinate from `along` in direction `step` where `across` lies within the segment."""
    best: float | None = None
    for coord, a0, a1 in segments:
        if not (a0 - 4 <= across <= a1 + 4):
            continue
        distance = (coord - along) * step
        if distance < RAY_MIN_DISTANCE:
            continue
        if best is None or distance < best:
            best = distance
    return best


def _median_distance(values: list[float | None]) -> float:
    found = sorted(v for v in values if v is not None)
    if len(found) * 2 <= len(values):
        return RAY_DEFAULT_DISTANCE
    return found[len(found) // 2]


def ray_region(
    horizontal: list[tuple], vertical: list[tuple], labels: list[tuple[float, float]]
) -> pymupdf.Rect | None:
    """Rectangle around room labels bounded by the nearest long strokes in each direction."""
    union: pymupdf.Rect | None = None
    for cx, cy in labels:
        up = _median_distance([_ray_hit(horizontal, cy, cx + o, -1) for o in RAY_OFFSETS])
        down = _median_distance([_ray_hit(horizontal, cy, cx + o, 1) for o in RAY_OFFSETS])
        left = _median_distance([_ray_hit(vertical, cx, cy + o, -1) for o in RAY_OFFSETS])
        right = _median_distance([_ray_hit(vertical, cx, cy + o, 1) for o in RAY_OFFSETS])
        box = pymupdf.Rect(cx - left, cy - up, cx + right, cy + down)
        union = box if union is None else union | box
    return union


SIG_CANVAS = 24
SIG_POOL = 3
TAG_MAX_DISTANCE = 16.0


def _is_electrical(path: dict[str, Any]) -> bool:
    color, fill = path.get("color"), path.get("fill")
    for value in (color, fill):
        if value and len(value) >= 3 and max(value[:3]) <= 0.25:
            return True
    return False


def _path_rect_inside(box: pymupdf.Rect, region: pymupdf.Rect) -> bool:
    return not (box.x1 < region.x0 or box.x0 > region.x1 or box.y1 < region.y0 or box.y0 > region.y1)


def _symbol_signature(paths: list[dict[str, Any]], bbox: pymupdf.Rect) -> str:
    """Scale-free shape signature: the cluster rasterized into a 24px box, pooled to 8x8 bits."""
    span = max(bbox.width, bbox.height, 1.0)
    scale = (SIG_CANVAS - 4) / span
    image = Image.new("L", (SIG_CANVAS, SIG_CANVAS), 0)
    draw = ImageDraw.Draw(image)
    off_x = (SIG_CANVAS - bbox.width * scale) / 2
    off_y = (SIG_CANVAS - bbox.height * scale) / 2
    for path in paths:
        filled = bool(path.get("fill")) and max(path["fill"][:3]) <= 0.25
        for item in path["items"]:
            points = [((x - bbox.x0) * scale + off_x, (y - bbox.y0) * scale + off_y) for x, y in _item_points(item)]
            if len(points) >= 2:
                draw.line(points, fill=255, width=1)
        if filled:
            r = path["rect"]
            draw.rectangle(
                [(r.x0 - bbox.x0) * scale + off_x, (r.y0 - bbox.y0) * scale + off_y,
                 (r.x1 - bbox.x0) * scale + off_x, (r.y1 - bbox.y0) * scale + off_y],
                fill=255,
            )
    grid = np.asarray(image) > 0
    pooled = grid.reshape(SIG_CANVAS // SIG_POOL, SIG_POOL, SIG_CANVAS // SIG_POOL, SIG_POOL).any(axis=(1, 3))
    bits = "".join("1" if v else "0" for v in pooled.flatten())
    aspect = "w" if bbox.width > 1.6 * bbox.height else "t" if bbox.height > 1.6 * bbox.width else "s"
    return f"{aspect}{int(bits, 2):x}"


def _endpoints(path: dict[str, Any]) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for item in path["items"]:
        pts = _item_points(item)
        if item[0] == "c":
            pts = [pts[0], pts[-1]]
        points.extend(pts)
    return points


def _strokes_connected(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two strokes belong to one glyph when their end points touch or one sits inside the other."""
    ra, rb = a["rect"], b["rect"]
    for outer, inner in ((ra, rb), (rb, ra)):
        if (outer.x0 - SYMBOL_JOIN_GAP <= inner.x0 and inner.x1 <= outer.x1 + SYMBOL_JOIN_GAP
                and outer.y0 - SYMBOL_JOIN_GAP <= inner.y0 and inner.y1 <= outer.y1 + SYMBOL_JOIN_GAP):
            return True
    limit = SYMBOL_JOIN_GAP * SYMBOL_JOIN_GAP
    for ax, ay in _endpoints(a):
        for bx, by in _endpoints(b):
            if (ax - bx) ** 2 + (ay - by) ** 2 <= limit:
                return True
    return False


def find_symbol_candidates(
    drawings: list[dict[str, Any]],
    region: pymupdf.Rect,
    words: list[tuple[pymupdf.Rect, str]],
) -> list[dict[str, Any]]:
    """Small clusters of electrical-colored strokes inside a region: candidate device symbols."""
    margin = pymupdf.Rect(
        region.x0 - SYMBOL_JOIN_GAP, region.y0 - SYMBOL_JOIN_GAP,
        region.x1 + SYMBOL_JOIN_GAP, region.y1 + SYMBOL_JOIN_GAP,
    )
    word_grid = _word_grid(words)
    paths = [
        d for d in drawings
        if _is_electrical(d)
        and _path_rect_inside(d["rect"], margin)
        and max(d["rect"].width, d["rect"].height) <= SYMBOL_PART_MAX_SPAN
        and not _inside_word(d["rect"], word_grid)
    ]
    parent = list(range(len(paths)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    cell = 8.0
    grid: dict[tuple[int, int], list[int]] = {}
    for i, d in enumerate(paths):
        r = d["rect"]
        for gx in range(int((r.x0 - SYMBOL_JOIN_GAP) // cell), int((r.x1 + SYMBOL_JOIN_GAP) // cell) + 1):
            for gy in range(int((r.y0 - SYMBOL_JOIN_GAP) // cell), int((r.y1 + SYMBOL_JOIN_GAP) // cell) + 1):
                grid.setdefault((gx, gy), []).append(i)
    for members in grid.values():
        for a in range(len(members)):
            ra = paths[members[a]]["rect"]
            for b in range(a + 1, len(members)):
                rb = paths[members[b]]["rect"]
                if (ra.x0 - SYMBOL_JOIN_GAP <= rb.x1 and rb.x0 - SYMBOL_JOIN_GAP <= ra.x1
                        and ra.y0 - SYMBOL_JOIN_GAP <= rb.y1 and rb.y0 - SYMBOL_JOIN_GAP <= ra.y1
                        and _strokes_connected(paths[members[a]], paths[members[b]])):
                    parent[find(members[a])] = find(members[b])
    clusters: dict[int, list[int]] = {}
    for i in range(len(paths)):
        clusters.setdefault(find(i), []).append(i)

    found: list[dict[str, Any]] = []
    for members in clusters.values():
        group = [paths[i] for i in members]
        bbox = pymupdf.Rect(group[0]["rect"])
        for d in group[1:]:
            bbox |= d["rect"]
        span = max(bbox.width, bbox.height)
        if span < SYMBOL_MIN_SPAN or span > SYMBOL_MAX_SPAN:
            continue
        if not region.contains(pymupdf.Point((bbox.x0 + bbox.x1) / 2, (bbox.y0 + bbox.y1) / 2)):
            continue
        kinds = {item[0] for d in group for item in d["items"]}
        if len(group) > MAX_SYMBOL_PATHS or (len(group) == 1 and kinds <= {"l"}):
            continue
        found.append({
            "rect": bbox,
            "signature": _symbol_signature(group, bbox),
            "paths": len(group),
            "tag": _nearest_tag(bbox, words),
        })
    return found


MAX_SYMBOL_PATHS = 40
WORD_CELL = 16.0
WORD_SLACK = 0.8


def _word_grid(words: list[tuple[pymupdf.Rect, str]]) -> dict[tuple[int, int], list[pymupdf.Rect]]:
    grid: dict[tuple[int, int], list[pymupdf.Rect]] = {}
    for rect, _ in words:
        for gx in range(int(rect.x0 // WORD_CELL), int(rect.x1 // WORD_CELL) + 1):
            for gy in range(int(rect.y0 // WORD_CELL), int(rect.y1 // WORD_CELL) + 1):
                grid.setdefault((gx, gy), []).append(rect)
    return grid


def _inside_word(box: pymupdf.Rect, grid: dict[tuple[int, int], list[pymupdf.Rect]]) -> bool:
    """True when a stroke lies inside a text word's box (text drawn again as vector outlines)."""
    for rect in grid.get((int((box.x0 + box.x1) / 2 // WORD_CELL), int((box.y0 + box.y1) / 2 // WORD_CELL)), ()):
        if (box.x0 >= rect.x0 - WORD_SLACK and box.x1 <= rect.x1 + WORD_SLACK
                and box.y0 >= rect.y0 - WORD_SLACK and box.y1 <= rect.y1 + WORD_SLACK):
            return True
    return False


def _nearest_tag(bbox: pymupdf.Rect, words: list[tuple[pymupdf.Rect, str]]) -> str:
    center = pymupdf.Point((bbox.x0 + bbox.x1) / 2, (bbox.y0 + bbox.y1) / 2)
    best, best_distance = "", TAG_MAX_DISTANCE + max(bbox.width, bbox.height) / 2
    for rect, text in words:
        distance = max(0.0, abs((rect.x0 + rect.x1) / 2 - center.x) - rect.width / 2) + max(
            0.0, abs((rect.y0 + rect.y1) / 2 - center.y) - rect.height / 2
        )
        if distance < best_distance:
            best, best_distance = text, distance
    return best


def contact_sheet(
    page: pymupdf.Page, items: list[dict[str, Any]], columns: int = 6, tile: int = 120
) -> Image.Image:
    """Grid of zoomed crops, each numbered with its index, for a vision model or a human."""
    rows = max(1, (len(items) + columns - 1) // columns)
    sheet = Image.new("RGB", (columns * tile, rows * (tile + 14)), "white")
    draw = ImageDraw.Draw(sheet)
    for index, item in enumerate(items):
        box = pymupdf.Rect(item["rect"])
        side = max(box.width, box.height, 8.0) + 10.0
        cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
        clip = pymupdf.Rect(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
        crop = render_clip(page, clip, tile / side)
        col, row = index % columns, index // columns
        sheet.paste(crop.resize((tile, tile)), (col * tile, row * (tile + 14) + 14))
        draw.rectangle([col * tile, row * (tile + 14), (col + 1) * tile - 1, (row + 1) * (tile + 14) - 1], outline=(200, 200, 200))
        draw.text((col * tile + 3, row * (tile + 14) + 1), str(index), fill=(200, 0, 0))
    return sheet


def render_clip(
    page: pymupdf.Page,
    clip: pymupdf.Rect,
    zoom: float,
    highlights: list[dict[str, Any]] | None = None,
) -> Image.Image:
    """Render a clip given in unrotated page coordinates, drawing highlight boxes on it.

    Each highlight is {"rect": Rect | 4-tuple, "color": (r, g, b), "label": str | None}.
    """
    matrix = page.rotation_matrix
    view = pymupdf.Rect(clip) * matrix
    view.normalize()
    pix = page.get_pixmap(clip=view, matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(image)
    for item in highlights or []:
        box = pymupdf.Rect(item["rect"]) * matrix
        box.normalize()
        pad = 3
        xy = [
            (box.x0 - view.x0) * zoom - pad,
            (box.y0 - view.y0) * zoom - pad,
            (box.x1 - view.x0) * zoom + pad,
            (box.y1 - view.y0) * zoom + pad,
        ]
        color = tuple(item.get("color", (255, 0, 0)))
        draw.rectangle(xy, outline=color, width=3)
        label = item.get("label")
        if label:
            draw.text((xy[0] + 2, max(0, xy[1] - 12)), str(label), fill=color)
    return image
