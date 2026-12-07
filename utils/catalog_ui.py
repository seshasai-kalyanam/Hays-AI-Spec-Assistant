"""Department → Project → Document picker as a compact specification panel."""

from __future__ import annotations

import re
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from utils.catalog import list_catalog_documents, list_departments, list_projects

_PROJECT_SEARCH = components.declare_component(
    "hays_project_search",
    path=str(Path(__file__).resolve().parent / "project_search_frontend"),
)
from utils.catalog_session import (
    clear_loaded_document,
    load_published_document,
    restore_last_selection_if_valid,
)


def _on_department_change() -> None:
    st.session_state.pop("catalog_project_id", None)
    st.session_state.pop("catalog_document_id", None)
    st.session_state.pop("sel_project", None)
    st.session_state.pop("sel_document", None)
    st.session_state.pop("project_find", None)
    clear_loaded_document()


def _on_project_change() -> None:
    st.session_state.pop("catalog_document_id", None)
    st.session_state.pop("sel_document", None)
    clear_loaded_document()


def _apply_project_match() -> None:
    picked = st.session_state.get("sel_project_match")
    if not picked:
        return
    st.session_state.sel_project = picked
    _on_project_change()


def _matching_project_ids(project_ids: list[str], labels: dict[str, str], query: str) -> list[str]:
    """Keep projects whose label contains every typed word and number."""
    tokens = re.findall(r"[a-z0-9]+", (query or "").lower())
    if not tokens:
        return list(project_ids)
    matched = []
    for pid in project_ids:
        label = labels.get(pid, "").lower()
        if all(token in label for token in tokens):
            matched.append(pid)
    return matched


def _project_search_query(department_id: str) -> str:
    """Live search text. Each word or number updates the project list while typing."""
    typed = _PROJECT_SEARCH(
        value=st.session_state.get("project_find") or "",
        key=f"project_find_live_{department_id}",
        default="",
    )
    text = typed if isinstance(typed, str) else ""
    st.session_state.project_find = text
    return text


def _apply_chosen_document(chosen: str) -> None:
    previous = st.session_state.get("catalog_document_id")
    if previous and previous != chosen:
        import utils.chat_threads
        from utils.auth0_utils import get_user_email

        utils.chat_threads.persist_active_thread(get_user_email() or "", force=True)
        utils.chat_threads.hydrate_empty_thread(None)
        st.session_state["chat_history_page"] = 0
    st.session_state.catalog_document_id = chosen
    if previous != chosen or not st.session_state.get("loaded_pdf_names"):
        try:
            load_published_document(chosen)
        except Exception as exc:
            st.error(str(exc))
            clear_loaded_document()


def _project_banner(project_labels: dict[str, str], current_project: str | None) -> str:
    name = project_labels.get(current_project or "", "") if current_project else ""
    if not name:
        return "Select a specification"
    loaded = st.session_state.get("active_catalog_document") or {}
    pages = loaded.get("page_count") or 0
    if pages:
        return f"{name} · {pages} pages"
    return name


def render_document_picker() -> None:
    """Three dependent selects in one bordered panel. Loads assets when a document is chosen."""
    restore_last_selection_if_valid()
    departments = list_departments(include_archived=False)
    if not departments:
        st.info("No departments are available yet. An administrator needs to publish specification documents.")
        clear_loaded_document()
        return

    dept_ids = [str(d["id"]) for d in departments]
    dept_labels = {str(d["id"]): d["name"] for d in departments}
    current_dept = st.session_state.get("sel_department")
    if current_dept not in dept_ids:
        current_dept = st.session_state.get("catalog_department_id")
    if current_dept not in dept_ids:
        current_dept = dept_ids[0]
    st.session_state.catalog_department_id = current_dept

    projects = list_projects(current_dept, include_archived=False)
    project_ids = [str(p["id"]) for p in projects]
    project_labels = {
        str(p["id"]): (f"{p['project_number']} — {p['name']}" if p.get("project_number") else p["name"])
        for p in projects
    }
    current_project = st.session_state.get("sel_project")
    if current_project not in project_ids:
        current_project = st.session_state.get("catalog_project_id")
    if project_ids and current_project not in project_ids:
        current_project = project_ids[0]
    if current_project:
        st.session_state.catalog_project_id = current_project

    with st.container(border=True, gap="xxsmall", key="hays_spec_picker"):
        st.caption(_project_banner(project_labels, current_project))
        st.caption("Find project")
        project_query = _project_search_query(current_dept)
        dept_col, project_col, document_col = st.columns(3, gap="small")
        with dept_col:
            st.selectbox(
                "Department",
                dept_ids,
                index=dept_ids.index(current_dept),
                format_func=lambda i: dept_labels.get(i, i),
                key="sel_department",
                on_change=_on_department_change,
            )
            st.session_state.catalog_department_id = st.session_state.sel_department

        if not projects:
            with project_col:
                st.selectbox("Project", ["—"], disabled=True, key="sel_project_empty")
            with document_col:
                st.selectbox("Document", ["—"], disabled=True, key="sel_document_empty")
            st.caption("No active projects in this department.")
            clear_loaded_document()
            return

        visible_projects = _matching_project_ids(project_ids, project_labels, project_query)
        if current_project and st.session_state.get("sel_project") not in project_ids:
            st.session_state.sel_project = current_project
        with project_col:
            if project_query.strip() and not visible_projects:
                st.selectbox(
                    "Project",
                    [current_project],
                    index=0,
                    format_func=lambda i: project_labels.get(i, i),
                    key="sel_project",
                    disabled=True,
                )
                st.caption("No projects match that search.")
            elif st.session_state.get("sel_project") not in visible_projects:
                st.selectbox(
                    "Project",
                    visible_projects,
                    index=0,
                    format_func=lambda i: project_labels.get(i, i),
                    key="sel_project_match",
                    on_change=_apply_project_match,
                )
            else:
                st.selectbox(
                    "Project",
                    visible_projects,
                    index=visible_projects.index(st.session_state.sel_project),
                    format_func=lambda i: project_labels.get(i, i),
                    key="sel_project",
                    on_change=_on_project_change,
                )
            st.session_state.catalog_project_id = st.session_state.get("sel_project") or current_project

        documents = list_catalog_documents(
            st.session_state.catalog_project_id,
            published_only=True,
            include_archived=False,
        )
        if not documents:
            with document_col:
                st.selectbox("Document", ["—"], disabled=True, key="sel_document_empty")
            st.caption("No published documents in this project.")
            clear_loaded_document()
            return

        doc_ids = [str(d["id"]) for d in documents]
        doc_labels = {str(d["id"]): d["display_filename"] for d in documents}
        current_doc = st.session_state.get("catalog_document_id")
        if current_doc not in doc_ids:
            current_doc = None
        options = [""] + doc_ids
        index = options.index(current_doc) if current_doc in options else 0
        with document_col:
            chosen = st.selectbox(
                "Document",
                options,
                index=index,
                format_func=lambda i: "Select a document…" if i == "" else doc_labels.get(i, i),
                key="sel_document",
            )

        if not chosen:
            clear_loaded_document()
            st.session_state.catalog_document_id = None
            return

        _apply_chosen_document(chosen)
