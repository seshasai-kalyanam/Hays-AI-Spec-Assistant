"""Load a published catalog document into the chat/viewer session without reprocessing."""

from __future__ import annotations

from typing import Any

import streamlit as st

from utils.catalog import get_blob_bytes, get_published_document_for_user
from utils.identity import current_user, save_last_catalog_selection
from utils.pdf_chat_ui import init_pdf_session_state


def selected_catalog_ids() -> dict[str, str | None]:
    return {
        "department_id": st.session_state.get("catalog_department_id"),
        "project_id": st.session_state.get("catalog_project_id"),
        "document_id": st.session_state.get("catalog_document_id"),
    }


def clear_loaded_document() -> None:
    init_pdf_session_state()
    st.session_state.spec_documents_by_upload = {}
    st.session_state.pdf_viewer_files_by_upload = {}
    st.session_state.loaded_pdf_names = []
    st.session_state.processed_pdf_names = set()
    st.session_state.pop("selected_citation_pdf", None)
    st.session_state.pop("selected_citation_page", None)
    st.session_state.pop("selected_citation_pages", None)
    st.session_state.pop("active_catalog_document", None)
    st.session_state.pop("active_document_version_id", None)


def load_published_document(document_id: str) -> dict[str, Any]:
    """Authorize, fetch original bytes + vector id, and pin them on session_state."""
    doc = get_published_document_for_user(document_id)
    pdf_bytes = get_blob_bytes(str(doc["blob_id"]))
    if not pdf_bytes:
        raise RuntimeError("The original PDF could not be loaded from storage.")
    init_pdf_session_state()
    name = doc["display_filename"]
    st.session_state.spec_documents_by_upload = {
        name: {
            "document_id": str(doc["vector_document_id"]),
            "page_count": doc.get("page_count") or 0,
            "chunk_count": doc.get("chunk_count") or 0,
            "file_name": name,
            "reused": True,
        }
    }
    st.session_state.pdf_viewer_files_by_upload = {name: pdf_bytes}
    st.session_state.loaded_pdf_names = [name]
    st.session_state.processed_pdf_names = {name}
    st.session_state.active_catalog_document = doc
    st.session_state.active_document_version_id = str(doc.get("current_version_id") or "")
    st.session_state.selected_citation_pdf = name
    user = current_user()
    if user:
        save_last_catalog_selection(
            str(user["id"]),
            str(doc.get("department_id")),
            str(doc.get("project_id")),
            str(doc["id"]),
        )
    return doc


def restore_last_selection_if_valid() -> None:
    """Restore the user's last department/project/document when those IDs still exist."""
    if st.session_state.get("catalog_selection_restored"):
        return
    st.session_state["catalog_selection_restored"] = True
    user = current_user()
    if not user:
        return
    doc_id = user.get("last_document_id")
    if not doc_id:
        st.session_state.catalog_department_id = user.get("last_department_id")
        st.session_state.catalog_project_id = user.get("last_project_id")
        return
    try:
        doc = get_published_document_for_user(str(doc_id))
    except Exception:
        return
    st.session_state.catalog_department_id = str(doc["department_id"])
    st.session_state.catalog_project_id = str(doc["project_id"])
    st.session_state.catalog_document_id = str(doc["id"])
    try:
        load_published_document(str(doc["id"]))
    except Exception:
        st.session_state.pop("catalog_document_id", None)
