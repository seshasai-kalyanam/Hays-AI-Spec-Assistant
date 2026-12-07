"""Continuous PDF viewer. Zoom and pan stay in the browser component."""

from __future__ import annotations

import base64
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components


def _encoded_pdf(doc_key: str, pdf_bytes: bytes) -> str:
    """Encode each document once so a page jump does not rebuild the payload."""
    cache = st.session_state.setdefault("_continuous_pdf_b64", {})
    cached = cache.get(doc_key)
    if isinstance(cached, str) and cached:
        return cached
    encoded = base64.b64encode(pdf_bytes).decode("ascii")
    cache[doc_key] = encoded
    return encoded


_COMPONENT = components.declare_component(
    "hays_pdf_continuous",
    path=str(Path(__file__).resolve().parent / "pdf_viewer_frontend"),
)


def render_continuous_pdf(
    pdf_bytes: bytes,
    *,
    doc_key: str,
    target_page: int,
    target_token: str,
    highlights: list[dict],
    height: int = 560,
) -> dict | None:
    """Show the original PDF. Returns the component value when the script reports an error."""
    encoded = _encoded_pdf(doc_key, pdf_bytes)
    value = _COMPONENT(
        pdf_b64=encoded,
        doc_key=doc_key,
        target_page=int(target_page),
        target_token=str(target_token or ""),
        highlights=highlights,
        height=int(height),
        key=f"hays_pdf_continuous_{doc_key}",
        default=None,
    )
    return value if isinstance(value, dict) else None
