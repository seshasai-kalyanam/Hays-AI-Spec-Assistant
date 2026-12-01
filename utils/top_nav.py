"""Top menu shared by the main assistant pages."""

from __future__ import annotations

import streamlit as st

TOP_MENU_ITEMS = (
    ("app.py", "Specifications Chat", ":material/chat:"),
    ("pages/spec_checklist.py", "Spec Checklist", ":material/checklist:"),
    ("pages/review_drawing.py", "Review Drawing", ":material/architecture:"),
)


def render_top_menu() -> None:
    """Horizontal page links; Streamlit highlights the current page."""
    with st.container(horizontal=True, gap="small"):
        for page, label, icon in TOP_MENU_ITEMS:
            st.page_link(page, label=label, icon=icon)
