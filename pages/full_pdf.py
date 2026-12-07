"""Open one published specification PDF in its own tab."""

from __future__ import annotations

import streamlit as st

from utils.app_state import bootstrap
from utils.catalog import get_blob_bytes, get_published_document_for_user, get_version_evidence_row
from utils.identity import AuthorizationError, require_authenticated_hays_user
from utils.pdf_citation_viewer import count_pdf_pages
from utils.pdf_continuous_viewer import render_continuous_pdf
from utils.login_landing import render_hays_app_header
from utils.ui_theme import inject_gpt_inspired_layout_css


def _step_page(page_key: str, delta: int, page_count: int) -> None:
    current = int(st.session_state.get(page_key) or 1)
    st.session_state[page_key] = min(page_count, max(1, current + delta))


def _query_value(name: str) -> str:
    raw = st.query_params.get(name, "")
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    return str(raw or "").strip()


def _pdf_bytes(document_id: str, version_id: str) -> tuple[str, bytes]:
    document = get_published_document_for_user(document_id)
    filename = str(document.get("display_filename") or "specification.pdf")
    blob_id = str(document.get("blob_id") or "")
    if version_id:
        row = get_version_evidence_row(version_id)
        if (
            row
            and str(row.get("document_id")) == document_id
            and row.get("publication_status") == document.get("publication_status")
            and row.get("blob_id")
        ):
            blob_id = str(row["blob_id"])
            filename = str(row.get("display_filename") or filename)
    pdf_bytes = get_blob_bytes(blob_id) if blob_id else None
    if not pdf_bytes:
        raise AuthorizationError("This PDF is no longer available.")
    return filename, pdf_bytes


def _load_pdf(document_id: str, version_id: str) -> tuple[str, bytes]:
    """Keep the downloaded PDF for this tab so page jumps do not fetch it again."""
    cache_key = f"full_pdf_cache_{document_id}_{version_id}"
    cached = st.session_state.get(cache_key)
    if isinstance(cached, tuple) and len(cached) == 2 and isinstance(cached[1], bytes) and cached[1]:
        return str(cached[0]), cached[1]
    loaded = _pdf_bytes(document_id, version_id)
    st.session_state[cache_key] = loaded
    return loaded


def main() -> None:
    st.set_page_config(
        page_title="Full PDF · Hays Specifications Assistant",
        page_icon="img/favicon.ico",
        layout="wide",
    )
    require_authenticated_hays_user()
    bootstrap()
    inject_gpt_inspired_layout_css()
    render_hays_app_header()
    document_id = _query_value("document_id")
    version_id = _query_value("version_id")
    if not document_id:
        st.error("Open a specification from the chat page, then use View full PDF.")
        st.stop()
    try:
        cache_key = f"full_pdf_cache_{document_id}_{version_id}"
        if cache_key in st.session_state:
            filename, pdf_bytes = _load_pdf(document_id, version_id)
        else:
            with st.spinner("Opening PDF…"):
                filename, pdf_bytes = _load_pdf(document_id, version_id)
    except AuthorizationError as exc:
        st.error(str(exc))
        st.stop()
    except Exception as exc:
        st.error(f"Could not open this PDF. {exc}")
        st.stop()
    page_count = max(1, count_pdf_pages(pdf_bytes))
    page_key = f"full_pdf_page_{document_id}"
    if page_key not in st.session_state:
        st.session_state[page_key] = 1
    st.caption(f"**{filename}** · {page_count} pages")
    page_col, prev_col, next_col = st.columns([1.2, 0.4, 0.4], gap="small")
    with prev_col:
        st.button(
            "Previous",
            key=f"{page_key}_prev",
            disabled=int(st.session_state.get(page_key) or 1) <= 1,
            on_click=_step_page,
            args=(page_key, -1, page_count),
            width="stretch",
        )
    with next_col:
        st.button(
            "Next",
            key=f"{page_key}_next",
            disabled=int(st.session_state.get(page_key) or 1) >= page_count,
            on_click=_step_page,
            args=(page_key, 1, page_count),
            width="stretch",
        )
    with page_col:
        page = st.number_input(
            "Jump to page",
            min_value=1,
            max_value=page_count,
            step=1,
            key=page_key,
        )
    st.caption("Scroll through the whole PDF. Jump to page, Previous, and Next move to that page.")
    render_continuous_pdf(
        pdf_bytes,
        doc_key=f"{document_id}_{version_id}",
        target_page=int(page),
        target_token=str(int(page)),
        highlights=[],
        height=1100,
    )


if __name__ == "__main__":
    main()
