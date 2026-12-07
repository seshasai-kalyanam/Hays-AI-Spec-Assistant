"""Electrical-first ranking for specification retrieval.

Boosts comparable electrical hits. It does not drop other trades, and it does
not add a second model or embedding call.
"""

from __future__ import annotations

import re

# CSI divisions that carry electrical scope in this app's specifications.
_ELECTRICAL_DIVISIONS = {"26": 0.08, "27": 0.04, "28": 0.04}
_ELECTRICAL_TITLE_RE = re.compile(
    r"\b(electrical|ground(?:ing)?|lighting|panelboard|switchgear|switchboard|"
    r"conduit|fire alarm|communication|low[- ]voltage|controls?)\b",
    re.IGNORECASE,
)
_OTHER_TRADE_RE = re.compile(
    r"\b(mechanical|hvac|plumbing|plumber|duct(?:work)?|hydronic|sprinkler|"
    r"fire protection|division\s*22|division\s*23|div(?:ision)?\s*22|div(?:ision)?\s*23)\b",
    re.IGNORECASE,
)
_ELECTRICAL_ASK_RE = re.compile(
    r"\b(electrical|division\s*26|div(?:ision)?\s*26|lighting|panelboard|switchgear|"
    r"conduit|grounding|fire alarm|communications?)\b",
    re.IGNORECASE,
)
_EXPANSION = "electrical specification Division 26 equipment installation grounding power lighting"


def division_of(section_number: str | None) -> str:
    digits = re.sub(r"\D", "", section_number or "")
    return digits[:2] if len(digits) >= 2 else ""


def trade_intent(query: str) -> str:
    """ambiguous, electrical, other, or coordination."""
    text = query or ""
    other = bool(_OTHER_TRADE_RE.search(text))
    electrical = bool(_ELECTRICAL_ASK_RE.search(text))
    if other and electrical:
        return "coordination"
    if other:
        return "other"
    if electrical:
        return "electrical"
    return "ambiguous"


def prefer_electrical(query: str) -> bool:
    """Explicit questions about another trade stay ranked by that question."""
    return trade_intent(query) != "other"


def retrieval_query(query: str) -> str:
    """Search text. Ambiguous questions also name electrical scope. The user question is unchanged."""
    text = (query or "").strip()
    if not text or trade_intent(text) != "ambiguous":
        return text
    return f"{text}\n{_EXPANSION}"


def electrical_bonus(section_number: str | None, section_title: str | None) -> float:
    """Small score bump so comparable electrical hits rank first. Zero for other divisions."""
    bonus = _ELECTRICAL_DIVISIONS.get(division_of(section_number), 0.0)
    if _ELECTRICAL_TITLE_RE.search(section_title or ""):
        bonus = max(bonus, 0.03)
    return bonus


def apply_electrical_preference(
    ranked: list[tuple[tuple[str, int], float]],
    sections: dict[tuple[str, int], tuple[str | None, str | None]],
) -> list[tuple[tuple[str, int], float]]:
    """Re-rank fused hits. Non-electrical hits stay in the list."""
    adjusted = []
    for key, score in ranked:
        section_number, section_title = sections.get(key, (None, None))
        adjusted.append((key, score * (1.0 + electrical_bonus(section_number, section_title))))
    adjusted.sort(key=lambda item: item[1], reverse=True)
    return adjusted
