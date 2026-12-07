"""Evidence highlighting for cited specification pages.

Finds the passages on the cited PDF pages that back up an answer, then draws filled
highlighter boxes into a small PDF made of just those pages: yellow for the key
requirement, green for supporting text. The viewer component only draws outlines, so
the fills are drawn into the pages themselves.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from utils.spec_chunking import (
    ARTICLE_RE,
    PARAGRAPH_RE,
    SECTION_FOOTER_RE,
    SECTION_HEADING_RE,
)

KEY_RGB = (255, 214, 0)
SUPPORT_RGB = (110, 210, 110)
FILL_ALPHA = 200
BOX_PAD_PT = 0.8

MAX_CLAIMS = 6
CLAIM_MAX_CHARS = 700
FALLBACK_CLAIM_CHARS = 1500

ITEM_SENTENCE_SPLIT_CHARS = 320
MIN_UNIT_CHARS = 30
MIN_KEY_SCORE = 0.75
KEY_RATIO = 0.6
MAX_KEYS_PER_CLAIM = 3
SUPPORT_MIN_SCORE = 0.3
FOLLOW_RATIO = 0.35
MAX_SUPPORT_UNITS = 12

_INLINE_CITATION_RE = re.compile(
    r"\*{0,2}\(?\s*Section\s+(?P<sec>\d{2}\s?\d{2}\s?\d{2}(?:\.\d{1,2})?)\s*,?\s*"
    r"Pages?\s+(?P<p1>\d+)(?:\s*[-–—]\s*(?P<p2>\d+))?"
    r"(?:\s+of\s+\d+)?(?:\s*,\s*[^()\n;*]*?\.pdf)?\s*\)?\*{0,2}",
    re.IGNORECASE,
)
_SOURCES_HEADING_RE = re.compile(r"(?im)^\s*\**sources\**\s*$")
_MARKDOWN_NOISE_RE = re.compile(r"[*_#`>]+|^\s*[-•]\s+", re.MULTILINE)
_SENTENCE_GAP_RE = re.compile(r"(?<=[.;:])\s+")
_LINE_RE = re.compile(r"[^\r\n]+")
_WORD_RE = re.compile(r"[a-z0-9]+(?:[./-][a-z0-9]+)*")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "are", "was", "were", "with", "that", "this", "from", "have",
        "has", "had", "will", "shall", "must", "should", "would", "could", "may", "can",
        "not", "any", "all", "each", "per", "its", "their", "than", "then", "into", "such",
        "also", "only", "other", "which", "where", "when", "what", "who", "how", "but",
        "provide", "provided", "specified", "specification", "specifications", "section",
        "page", "pages", "uploaded", "pdf", "requires", "required", "require", "per",
    }
)


@dataclass
class _Unit:
    page: int
    start: int
    count: int
    text: str
    item: int
    kind: str
    tokens: list[str] = field(default_factory=list)


@dataclass
class _PageUnits:
    number: int
    units: list[_Unit]
    items: list[list[int]]
    kinds: list[str]
    lead_ins: list[bool]


@dataclass(frozen=True)
class HighlightResult:
    """Mini PDF of the cited pages with highlights drawn in, plus a scroll anchor."""

    pdf_bytes: bytes
    pages: list[int]
    anchor: dict | None
    key_count: int
    support_count: int


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _answer_body(answer_text: str) -> str:
    return _SOURCES_HEADING_RE.split(answer_text or "", maxsplit=1)[0]


def _clean_claim(text: str) -> str:
    return _squash(_MARKDOWN_NOISE_RE.sub(" ", _INLINE_CITATION_RE.sub(" ", text or "")))


def _cites_target(match: re.Match[str], target: str, pages: range) -> bool:
    start = int(match.group("p1"))
    end = int(match.group("p2") or start)
    same_pages = start <= pages.stop - 1 and end >= pages.start
    return same_pages or (bool(target) and _digits(match.group("sec")) == target)


def claims_for_source(
    answer_text: str, section: str | None, page_start: int, page_end: int = 0
) -> list[str]:
    """Answer statements whose inline citation points at this source (section or pages).

    Falls back to the whole answer body when the answer has no matching inline citations.
    """
    body = _answer_body(answer_text)
    pages = range(page_start, max(page_end, page_start) + 1)
    target = _digits(section)
    claims: list[str] = []
    pending: list[str] = []
    for line in body.splitlines():
        if not line.strip():
            pending.clear()
            continue
        matches = list(_INLINE_CITATION_RE.finditer(line))
        if not matches:
            pending.append(line)
            continue
        text = _clean_claim(" ".join([*pending, line]))
        pending.clear()
        if text and any(_cites_target(m, target, pages) for m in matches):
            claims.append(text[:CLAIM_MAX_CHARS])
    unique = list(dict.fromkeys(claims))[:MAX_CLAIMS]
    if unique:
        return unique
    whole = _clean_claim(body)
    return [whole[:FALLBACK_CLAIM_CHARS]] if whole else []


def _content_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for word in _WORD_RE.findall((text or "").lower()):
        word = word.strip("./-")
        has_digit = any(ch.isdigit() for ch in word)
        if not word or word in _STOPWORDS or (len(word) < 3 and not has_digit):
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.append(word)
    return tokens


def _weight(token: str) -> float:
    return 2.0 if any(ch.isdigit() for ch in token) else 1.0


def _score(tokens: list[str], claim_set: set[str], claim_pairs: set[tuple[str, str]]) -> float:
    """How strongly a passage's content words, numbers and word pairs show up in the claim."""
    unique = set(tokens)
    shared = unique & claim_set
    if len(shared) < 2:
        return 0.0
    overlap = sum(_weight(t) for t in shared)
    pairs = sum(1 for pair in zip(tokens, tokens[1:]) if pair in claim_pairs)
    total = sum(_weight(t) for t in unique)
    return (overlap + 1.5 * pairs) / (total**0.5 + 1.0)


def _item_spans(raw: str) -> list[tuple[int, int]]:
    """Sentence spans inside one list item; short fragments merge into their neighbour."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for gap in _SENTENCE_GAP_RE.finditer(raw):
        spans.append((pos, gap.start()))
        pos = gap.end()
    spans.append((pos, len(raw)))
    merged: list[tuple[int, int]] = []
    open_start: int | None = None
    for start, end in spans:
        open_start = start if open_start is None else open_start
        if end - open_start < MIN_UNIT_CHARS:
            continue
        merged.append((open_start, end))
        open_start = None
    if open_start is not None:
        if merged:
            merged[-1] = (merged[-1][0], spans[-1][1])
        else:
            merged.append((open_start, spans[-1][1]))
    return merged


def _split_page(number: int, text: str) -> _PageUnits:
    """Split page text into spec items (A., 1., a. paragraphs, headings) and sentences."""
    groups: list[tuple[int, int, str]] = []
    current: list[tuple[int, int]] = []

    def flush(kind: str = "text") -> None:
        if current:
            groups.append((current[0][0], current[-1][1], kind))
            current.clear()

    for match in _LINE_RE.finditer(text):
        line = match.group().strip()
        if not line or SECTION_FOOTER_RE.match(line):
            continue
        is_heading = bool(SECTION_HEADING_RE.match(line) or ARTICLE_RE.match(line))
        if is_heading or PARAGRAPH_RE.match(line):
            flush()
        current.append((match.start(), match.end()))
        if is_heading:
            flush("heading")
    flush()

    units: list[_Unit] = []
    items: list[list[int]] = []
    kinds: list[str] = []
    lead_ins: list[bool] = []
    for item_index, (start, end, kind) in enumerate(groups):
        raw = text[start:end]
        spans = [(0, len(raw))] if kind == "heading" or len(raw) <= ITEM_SENTENCE_SPLIT_CHARS else _item_spans(raw)
        members: list[int] = []
        for span_start, span_end in spans:
            piece = _squash(raw[span_start:span_end])
            members.append(len(units))
            units.append(
                _Unit(
                    page=number,
                    start=start + span_start,
                    count=span_end - span_start,
                    text=piece,
                    item=item_index,
                    kind=kind,
                    tokens=_content_tokens(piece),
                )
            )
        items.append(members)
        kinds.append(kind)
        lead_ins.append(_squash(raw).endswith(":"))
    return _PageUnits(number, units, items, kinds, lead_ins)


def _support_units(
    page: _PageUnits,
    unit_index: int,
    scores: dict[tuple[int, int], float],
    best: float,
) -> list[int]:
    """Neighbouring sentences, the lead-in or heading above, and strongly related items below."""
    unit = page.units[unit_index]
    members = page.items[unit.item]
    position = members.index(unit_index)
    found = [members[p] for p in (position - 1, position + 1) if 0 <= p < len(members)]
    found += [u for u in members if scores.get((page.number, u), 0.0) >= SUPPORT_MIN_SCORE]
    for back in range(unit.item - 1, max(unit.item - 5, -1), -1):
        if page.kinds[back] == "heading" or page.lead_ins[back]:
            found += page.items[back]
            break
    for forward in range(unit.item + 1, min(unit.item + 3, len(page.items))):
        if page.kinds[forward] != "text":
            break
        top = max(scores.get((page.number, u), 0.0) for u in page.items[forward])
        if top >= FOLLOW_RATIO * best:
            found += page.items[forward]
    return found


def _classify_units(
    pages: list[_PageUnits], claims: list[str], section: str | None
) -> dict[tuple[int, int], str]:
    """Mark units as "key" (best match for a claim) or "support" (context around a key)."""
    keys: dict[tuple[int, int], str] = {}
    supports: dict[tuple[int, int], str] = {}
    by_number = {page.number: page for page in pages}
    for claim in claims:
        tokens = _content_tokens(claim)
        if len(tokens) < 2:
            continue
        claim_set, claim_pairs = set(tokens), set(zip(tokens, tokens[1:]))
        scores = {
            (page.number, index): _score(unit.tokens, claim_set, claim_pairs)
            for page in pages
            for index, unit in enumerate(page.units)
            if unit.kind == "text"
        }
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        if not ranked or ranked[0][1] < MIN_KEY_SCORE:
            continue
        best = ranked[0][1]
        floor = max(MIN_KEY_SCORE, KEY_RATIO * best)
        for (number, index), score in ranked[:MAX_KEYS_PER_CLAIM]:
            if score < floor:
                break
            keys[(number, index)] = "key"
            for support in _support_units(by_number[number], index, scores, best):
                supports[(number, support)] = "support"
    if not keys:
        target = _digits(section)
        for page in pages:
            for index, unit in enumerate(page.units):
                heading = SECTION_HEADING_RE.match(unit.text) if unit.kind == "heading" else None
                if heading and target and _digits(heading.group(1)) == target:
                    supports[(page.number, index)] = "support"
    limited = dict(list(supports.items())[:MAX_SUPPORT_UNITS])
    return {**limited, **keys}


def _line_boxes(rects: list[tuple[float, float, float, float]]) -> list[list[float]]:
    """Merge per-word rectangles (left, bottom, right, top) into one box per text line."""
    boxes: list[list[float]] = []
    for left, bottom, right, top in sorted(rects, key=lambda r: (-r[3], r[0])):
        if right - left < 0.5 or top - bottom < 1.0:
            continue
        for box in boxes:
            overlap = min(box[3], top) - max(box[1], bottom)
            if overlap > 0.5 * min(box[3] - box[1], top - bottom):
                box[0], box[1] = min(box[0], left), min(box[1], bottom)
                box[2], box[3] = max(box[2], right), max(box[3], top)
                break
        else:
            boxes.append([left, bottom, right, top])
    return boxes


def _unit_boxes(textpage, unit: _Unit) -> list[list[float]]:
    count = textpage.count_rects(unit.start, unit.count)
    return _line_boxes([tuple(textpage.get_rect(i)) for i in range(count)])


def _draw_box(page, box: list[float], rgb: tuple[int, int, int]) -> None:
    left, bottom, right, top = box
    pad = BOX_PAD_PT
    shape = pdfium_c.FPDFPageObj_CreateNewRect(
        left - pad, bottom - pad, right - left + 2 * pad, top - bottom + 2 * pad
    )
    pdfium_c.FPDFPageObj_SetFillColor(shape, *rgb, FILL_ALPHA)
    pdfium_c.FPDFPath_SetDrawMode(shape, pdfium_c.FPDF_FILLMODE_WINDING, False)
    pdfium_c.FPDFPageObj_SetBlendMode(shape, b"Multiply")
    pdfium_c.FPDFPage_InsertObject(page.raw, shape)


def _burn_highlights(
    source,
    pages: list[int],
    boxes_by_page: dict[int, list[tuple[list[float], str]]],
) -> bytes:
    """Copy the cited pages into a new PDF and draw the highlight boxes on them."""
    target = pdfium.PdfDocument.new()
    try:
        target.import_pages(source, [number - 1 for number in pages])
        for index, number in enumerate(pages):
            page = target[index]
            try:
                for box, kind in boxes_by_page.get(number, []):
                    _draw_box(page, box, KEY_RGB if kind == "key" else SUPPORT_RGB)
                pdfium_c.FPDFPage_GenerateContent(page.raw)
            finally:
                page.close()
        buffer = io.BytesIO()
        target.save(buffer)
        return buffer.getvalue()
    finally:
        target.close()


COORDINATE_SYSTEM = "pdf_pt_top_left"


def locate_highlight_boxes(
    pdf_bytes: bytes,
    pages: list[int],
    claims: list[str],
    section: str | None = None,
) -> list[dict]:
    """Highlight rectangles for claims. Empty when nothing matches. Nothing is stored."""
    if not pdf_bytes or not pages or not claims:
        return []
    located = _locate_boxes(pdf_bytes, pages, claims, section)
    if not located:
        return []
    boxes_by_page, heights = located
    regions: list[dict] = []
    for number, entries in boxes_by_page.items():
        page_height = heights[number]
        for (left, bottom, right, top), kind in entries:
            regions.append(
                {
                    "page": number,
                    "x": round(left, 2),
                    "y": round(page_height - top, 2),
                    "width": round(max(right - left, 0.0), 2),
                    "height": round(max(top - bottom, 0.0), 2),
                    "kind": kind,
                    "coordinate_system": COORDINATE_SYSTEM,
                }
            )
    return regions


def _locate_boxes(
    pdf_bytes: bytes,
    pages: list[int],
    claims: list[str],
    section: str | None,
) -> tuple[dict[int, list[tuple[list[float], str]]], dict[int, float]] | None:
    source = None
    opened: list = []
    try:
        source = pdfium.PdfDocument(pdf_bytes)
        parsed: list[_PageUnits] = []
        textpages: dict[int, object] = {}
        heights: dict[int, float] = {}
        for number in sorted(set(pages)):
            if not 1 <= number <= len(source):
                continue
            page = source[number - 1]
            opened.append(page)
            textpage = page.get_textpage()
            opened.append(textpage)
            textpages[number] = textpage
            heights[number] = float(page.get_height())
            parsed.append(_split_page(number, textpage.get_text_range()))
        marks = _classify_units(parsed, claims, section)
        if not marks:
            return None
        boxes_by_page: dict[int, list[tuple[list[float], str]]] = {}
        for page_units in parsed:
            for index, unit in enumerate(page_units.units):
                kind = marks.get((page_units.number, index))
                if kind:
                    for box in _unit_boxes(textpages[page_units.number], unit):
                        boxes_by_page.setdefault(page_units.number, []).append((box, kind))
        if not boxes_by_page:
            return None
        return boxes_by_page, heights
    except Exception:
        return None
    finally:
        for handle in reversed(opened):
            try:
                handle.close()
            except Exception:
                pass
        if source is not None:
            source.close()


def build_highlighted_pdf(
    pdf_bytes: bytes,
    pages: list[int],
    claims: list[str],
    section: str | None = None,
) -> HighlightResult | None:
    """Highlight the evidence for ``claims`` on ``pages`` (one-based). None when nothing matched."""
    if not pdf_bytes or not pages or not claims:
        return None
    located = _locate_boxes(pdf_bytes, pages, claims, section)
    if not located:
        return None
    boxes_by_page, heights = located
    ordered = sorted(boxes_by_page)
    source = None
    try:
        source = pdfium.PdfDocument(pdf_bytes)
        anchor = _scroll_anchor(ordered, boxes_by_page, heights)
        data = _burn_highlights(source, ordered, boxes_by_page)
        counts = {"key": 0, "support": 0}
        for entries in boxes_by_page.values():
            for _, kind in entries:
                counts[kind] += 1
        return HighlightResult(data, ordered, anchor, counts["key"], counts["support"])
    except Exception:
        return None
    finally:
        if source is not None:
            source.close()


def _scroll_anchor(
    ordered: list[int],
    boxes_by_page: dict[int, list[tuple[list[float], str]]],
    heights: dict[int, float],
) -> dict | None:
    """Invisible annotation on the first key box (else first box) so the viewer can scroll to it."""
    for wanted in ("key", "support"):
        for mini_index, number in enumerate(ordered, start=1):
            for (left, bottom, right, top), kind in boxes_by_page.get(number, []):
                if kind == wanted:
                    return {
                        "page": mini_index,
                        "x": round(left, 2),
                        "y": round(heights[number] - top, 2),
                        "width": round(right - left, 2),
                        "height": round(top - bottom, 2),
                        "color": "rgba(0,0,0,0)",
                    }
    return None
