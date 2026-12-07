"""Admin catalog, processing, permissions, and pricing forms."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import streamlit as st

from utils.ai_usage import list_prices, upsert_model_price
from utils.deletion import (
    document_impact,
    permanently_delete_document,
    permanently_delete_project,
    project_impact,
)
from utils.catalog import (
    LIFECYCLE_DELETING,
    STATUS_ACTIVE,
    STATUS_ARCHIVED,
    STATUS_DELETING,
    STATUS_INACTIVE,
    archive_document,
    create_department,
    create_document_with_upload,
    create_project,
    get_catalog_document,
    list_catalog_documents,
    list_departments,
    list_processing_jobs,
    list_projects,
    replace_document_file,
    set_publication,
    update_department,
    update_project,
)
from utils.identity import (
    ROLE_ADMIN,
    ROLE_SUPER_ADMIN,
    AuthorizationError,
    current_user,
    find_user_by_email,
    grant_admin_role,
    is_super_admin,
    list_all_admin_assignments,
    require_admin,
    require_super_admin,
    revoke_admin_assignment,
)
from utils.llm_errors import format_llm_error
from utils.processing_jobs import attach_ready_index_for_document, drain_jobs, enqueue_retry
from utils.vector_store import list_ready_documents


def _actor():
    return require_admin()


def render_admin_departments() -> None:
    actor = _actor()
    st.subheader("Departments")
    with st.form("create_department"):
        name = st.text_input("Name")
        description = st.text_area("Description", height=80)
        if st.form_submit_button("Create department", type="primary"):
            try:
                create_department(actor, name, description)
                st.success("Department created.")
            except (AuthorizationError, ValueError) as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(format_llm_error(exc))

    rows = list_departments(include_archived=True, for_admin=True)
    if not rows:
        st.caption("No departments yet.")
        return
    for row in rows:
        with st.expander(f"{row['name']} ({row['status']})", expanded=False):
            new_name = st.text_input("Name", value=row["name"], key=f"dept_name_{row['id']}")
            new_desc = st.text_area(
                "Description",
                value=row.get("description") or "",
                key=f"dept_desc_{row['id']}",
                height=80,
            )
            new_status = st.selectbox(
                "Status",
                [STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED],
                index=[STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED].index(row["status"]),
                key=f"dept_status_{row['id']}",
            )
            if st.button("Save department", key=f"dept_save_{row['id']}"):
                try:
                    update_department(
                        actor,
                        str(row["id"]),
                        name=new_name,
                        description=new_desc,
                        status=new_status,
                    )
                    st.success("Saved.")
                except Exception as exc:
                    st.error(str(exc))


def render_admin_projects() -> None:
    actor = _actor()
    st.subheader("Projects")
    departments = list_departments(include_archived=False, for_admin=True)
    if not departments:
        st.info("Create a department first.")
        return
    dept_ids = [str(d["id"]) for d in departments]
    labels = {str(d["id"]): d["name"] for d in departments}
    dept_id = st.selectbox(
        "Department",
        dept_ids,
        format_func=lambda i: labels.get(i, i),
        key="admin_project_dept",
    )
    with st.form("create_project"):
        name = st.text_input("Project name")
        number = st.text_input("Project number")
        description = st.text_area("Description", height=80)
        if st.form_submit_button("Create project", type="primary"):
            try:
                create_project(actor, dept_id, name, project_number=number, description=description)
                st.success("Project created.")
            except Exception as exc:
                st.error(str(exc))

    for row in list_projects(dept_id, include_archived=True, for_admin=True):
        with st.expander(f"{row['name']} ({row['status']})", expanded=False):
            if row["status"] == STATUS_DELETING or is_super_admin():
                _render_project_delete(row)
            if row["status"] == STATUS_DELETING:
                continue
            new_name = st.text_input("Name", value=row["name"], key=f"proj_name_{row['id']}")
            new_num = st.text_input(
                "Project number",
                value=row.get("project_number") or "",
                key=f"proj_num_{row['id']}",
            )
            new_desc = st.text_area(
                "Description",
                value=row.get("description") or "",
                key=f"proj_desc_{row['id']}",
                height=80,
            )
            new_status = st.selectbox(
                "Status",
                [STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED],
                index=[STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED].index(row["status"]),
                key=f"proj_status_{row['id']}",
            )
            if st.button("Save project", key=f"proj_save_{row['id']}"):
                try:
                    update_project(
                        actor,
                        str(row["id"]),
                        name=new_name,
                        project_number=new_num,
                        description=new_desc,
                        status=new_status,
                    )
                    st.success("Saved.")
                except Exception as exc:
                    st.error(str(exc))


def render_admin_documents() -> None:
    actor = _actor()
    st.subheader("Documents")
    departments = list_departments(include_archived=False, for_admin=True)
    if not departments:
        st.info("Create a department first.")
        return
    dept_ids = [str(d["id"]) for d in departments]
    dept_labels = {str(d["id"]): d["name"] for d in departments}
    dept_id = st.selectbox(
        "Department",
        dept_ids,
        format_func=lambda i: dept_labels.get(i, i),
        key="admin_doc_dept",
    )
    projects = list_projects(dept_id, include_archived=False, for_admin=True)
    if not projects:
        st.info("Create a project first.")
        return
    project_ids = [str(p["id"]) for p in projects]
    project_labels = {str(p["id"]): p["name"] for p in projects}
    project_id = st.selectbox(
        "Project",
        project_ids,
        format_func=lambda i: project_labels.get(i, i),
        key="admin_doc_project",
    )

    uploads = st.file_uploader(
        "Upload specification PDF(s)",
        type=["pdf"],
        accept_multiple_files=True,
        key="admin_pdf_uploader",
    )
    if st.button("Upload and queue processing", type="primary") and uploads:
        for uploaded in uploads:
            try:
                create_document_with_upload(
                    actor, project_id, uploaded.name, uploaded.getvalue()
                )
                st.success(f"Queued {uploaded.name}")
            except Exception as exc:
                st.error(f"{uploaded.name}: {exc}")
        with st.spinner("Processing queued document(s)…"):
            drain_jobs(max_jobs=max(1, len(uploads)))

    flash = st.session_state.pop("admin_doc_flash", None)
    if flash:
        st.success(flash)

    docs = list_catalog_documents(project_id, published_only=False, include_archived=True)
    if not docs:
        st.caption("No documents in this project.")
        return
    for doc in docs:
        title = (
            f"{doc['display_filename']} · {doc['lifecycle_status']}"
            f" · {doc['publication_status']}"
        )
        with st.expander(title, expanded=doc.get("lifecycle_status") in {"uploaded", "processing", "failed"}):
            st.caption(
                f"Pages: {doc.get('page_count') or '—'} · "
                f"Size: {doc.get('file_size_bytes') or '—'} bytes · "
                f"Version: {doc.get('version_number') or '—'}"
            )
            needs_index = doc.get("lifecycle_status") in {"uploaded", "processing", "failed"}
            if needs_index:
                st.caption(
                    "Publish stays blocked until this catalog row is linked to a ready index. "
                    "The stuck processing job does not need to finish first."
                )
                if st.button("Attach existing index", type="primary", key=f"attach_{doc['id']}"):
                    try:
                        attached = attach_ready_index_for_document(actor, str(doc["id"]))
                        st.session_state["admin_doc_flash"] = (
                            f"Attached existing index ({attached.get('page_count') or 0} pages, "
                            f"{attached.get('chunk_count') or 0} chunks). You can Publish now."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
                ready = list_ready_documents(50)
                if ready:
                    choices = {
                        str(row["document_id"]): (
                            f"{row['file_name']} · {row.get('page_count') or '?'} pages · "
                            f"{str(row.get('file_hash') or '')[:10]}"
                        )
                        for row in ready
                    }
                    picked = st.selectbox(
                        "Or pick a ready index by name",
                        [""] + list(choices.keys()),
                        format_func=lambda i: "Select…" if i == "" else choices.get(i, i),
                        key=f"attach_pick_{doc['id']}",
                    )
                    if st.button("Attach selected index", key=f"attach_pick_go_{doc['id']}"):
                        if not picked:
                            st.error("Pick the matching ready index first.")
                        else:
                            try:
                                attached = attach_ready_index_for_document(
                                    actor, str(doc["id"]), vector_document_id=picked
                                )
                                st.session_state["admin_doc_flash"] = (
                                    f"Attached {attached.get('file_name') or 'index'}. You can Publish now."
                                )
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
            col_a, col_b, col_c = st.columns(3)
            with col_a:
                if st.button("Publish", key=f"pub_{doc['id']}", disabled=needs_index):
                    try:
                        set_publication(actor, str(doc["id"]), True)
                        st.success("Published.")
                    except Exception as exc:
                        st.error(str(exc))
            with col_b:
                if st.button("Unpublish", key=f"unpub_{doc['id']}"):
                    try:
                        set_publication(actor, str(doc["id"]), False)
                        st.success("Unpublished.")
                    except Exception as exc:
                        st.error(str(exc))
            with col_c:
                if st.button("Archive", key=f"arch_{doc['id']}"):
                    try:
                        archive_document(actor, str(doc["id"]))
                        st.success("Archived.")
                    except Exception as exc:
                        st.error(str(exc))
            replacement = st.file_uploader(
                "Replace PDF (new version)",
                type=["pdf"],
                key=f"replace_{doc['id']}",
            )
            if is_super_admin():
                _render_document_delete(doc)
            if replacement and st.button("Queue replacement", key=f"replace_go_{doc['id']}"):
                try:
                    replace_document_file(
                        actor, str(doc["id"]), replacement.name, replacement.getvalue()
                    )
                    drain_jobs(max_jobs=1)
                    st.success("Replacement queued and processing started.")
                except Exception as exc:
                    st.error(str(exc))


def _render_project_delete(row: dict) -> None:
    if not is_super_admin():
        if row.get("status") == STATUS_DELETING:
            st.caption("This project is being deleted.")
        return
    project_id = str(row["id"])
    pending = st.session_state.get("pending_project_delete") == project_id
    if row.get("status") == STATUS_DELETING:
        st.warning("Deletion did not finish. The project is already hidden from users.")
        if st.button("Retry delete", key=f"retry_proj_{project_id}"):
            _run_project_delete(project_id)
        return
    if st.button("Delete project", key=f"del_proj_{project_id}"):
        st.session_state["pending_project_delete"] = project_id
        pending = True
    if not pending:
        return
    impact = project_impact(project_id)
    st.warning(
        f"Permanently delete {impact['label']}: {impact['document_count']} document(s), "
        f"{impact['version_count']} version(s), including failed and unfinished uploads. "
        "Saved questions and cost history stay. Source evidence becomes unavailable."
    )
    if st.button("Confirm permanent delete", key=f"confirm_proj_{project_id}"):
        _run_project_delete(project_id)
    if st.button("Cancel", key=f"cancel_proj_{project_id}"):
        st.session_state.pop("pending_project_delete", None)


def _render_document_delete(doc: dict) -> None:
    if not is_super_admin():
        return
    document_id = str(doc["id"])
    if doc.get("lifecycle_status") == LIFECYCLE_DELETING:
        st.warning("Deletion did not finish. The document is already hidden from users.")
        if st.button("Retry delete", key=f"retry_doc_{document_id}"):
            _run_document_delete(document_id)
        return
    if st.button("Delete document", key=f"del_doc_{document_id}"):
        st.session_state["pending_document_delete"] = document_id
    if st.session_state.get("pending_document_delete") != document_id:
        return
    impact = document_impact(document_id)
    st.warning(
        f"Permanently delete {impact['label']} ({impact['version_count']} version(s)), "
        "including the PDF, extracted text, and search index. "
        "Saved questions and cost history stay. Source evidence becomes unavailable."
    )
    if st.button("Confirm permanent delete", key=f"confirm_doc_{document_id}"):
        _run_document_delete(document_id)
    if st.button("Cancel", key=f"cancel_doc_{document_id}"):
        st.session_state.pop("pending_document_delete", None)


def _run_document_delete(document_id: str) -> None:
    try:
        with st.spinner("Deleting document…"):
            result = permanently_delete_document(document_id)
        st.session_state.pop("pending_document_delete", None)
        counts = result.get("counts") or {}
        st.session_state["admin_doc_flash"] = (
            f"Deleted document. Removed {counts.get('documents', 0)} record(s), "
            f"{counts.get('blobs', 0)} file(s), {counts.get('vectors', 0)} index entr(ies)."
        )
        st.rerun()
    except AuthorizationError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(f"Delete failed. The document stays hidden. Retry: {exc}")


def _run_project_delete(project_id: str) -> None:
    try:
        with st.spinner("Deleting project…"):
            result = permanently_delete_project(project_id)
        st.session_state.pop("pending_project_delete", None)
        counts = result.get("counts") or {}
        st.session_state["admin_doc_flash"] = (
            f"Deleted project and {counts.get('documents', 0)} document(s)."
        )
        st.rerun()
    except AuthorizationError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(f"Delete failed. The project stays hidden. Retry: {exc}")


def render_admin_jobs() -> None:
    actor = _actor()
    st.subheader("Processing jobs")
    job_flash = st.session_state.pop("admin_job_flash", None)
    if job_flash:
        st.success(job_flash)
    if st.button("Process pending / stalled jobs"):
        with st.spinner("Processing…"):
            results = drain_jobs(max_jobs=5, include_processing=True)
        if not results:
            st.info("No pending jobs.")
        for item in results:
            if item.get("ok"):
                st.success(f"Job {item.get('job_id')}: done")
            else:
                st.error(f"Job {item.get('job_id')}: {item.get('error')}")
    jobs = list_processing_jobs(40)
    if not jobs:
        st.caption("No processing jobs yet.")
        return
    for job in jobs:
        st.markdown(
            f"**{job.get('display_filename')}** — {job.get('status')} "
            f"({int((job.get('progress_fraction') or 0) * 100)}%)"
        )
        if job.get("progress_message"):
            st.caption(job["progress_message"])
        if job.get("error_text"):
            st.caption(job["error_text"])
        if job.get("status") in {"pending", "processing"}:
            if st.button(
                "Complete with existing index (skip embed)",
                key=f"job_attach_{job['id']}",
            ):
                try:
                    attached = attach_ready_index_for_document(
                        actor, str(job["catalog_document_id"])
                    )
                    st.session_state["admin_job_flash"] = (
                        f"Linked ready index ({attached.get('page_count') or 0} pages). "
                        "Go to Documents and Publish."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        if job.get("status") == "failed":
            if st.button("Retry", key=f"retry_{job['id']}"):
                try:
                    enqueue_retry(actor, str(job["job_id"]))
                    drain_jobs(max_jobs=1)
                    st.success("Retry queued.")
                except Exception as exc:
                    st.error(str(exc))


def render_admin_permissions() -> None:
    require_super_admin()
    st.subheader("Admin assignments")
    st.caption("Grant or revoke Admin / Super Admin in the database. This does not change Auth0.")
    with st.form("grant_admin"):
        email = st.text_input("User email (must have signed in at least once)")
        role = st.selectbox("Role", [ROLE_ADMIN, ROLE_SUPER_ADMIN])
        if st.form_submit_button("Grant"):
            target = find_user_by_email(email)
            if not target:
                st.error("No user record for that email. They must sign in first.")
            else:
                try:
                    grant_admin_role(
                        target_user_id=str(target["id"]),
                        role=role,
                        granted_by_user_id=str(current_user()["id"]),
                    )
                    st.success(f"Granted {role} to {email}.")
                except Exception as exc:
                    st.error(str(exc))

    for row in list_all_admin_assignments():
        status = "active" if row.get("active") and not row.get("revoked_at") else "revoked"
        st.markdown(
            f"{row.get('email')} — **{row.get('role')}** ({row.get('scope_type')}) — {status}"
        )
        if status == "active":
            if st.button("Revoke", key=f"revoke_{row['id']}"):
                try:
                    revoke_admin_assignment(str(row["id"]), actor_user_id=str(current_user()["id"]))
                    st.success("Revoked.")
                except Exception as exc:
                    st.error(str(exc))


def render_admin_pricing() -> None:
    require_super_admin()
    st.subheader("Model pricing (USD per 1M tokens)")
    st.caption(
        "Rates are snapshotted onto each usage row. Changing a rate does not rewrite history. "
        "Chat model names used by this app must be entered explicitly; do not invent rates."
    )
    with st.form("add_price"):
        provider = st.text_input("Provider", value="openai")
        model = st.text_input("Model id")
        input_rate = st.text_input("Input / 1M")
        output_rate = st.text_input("Output / 1M")
        cached_rate = st.text_input("Cached input / 1M")
        embed_rate = st.text_input("Embedding / 1M")
        note = st.text_input("Source note", value="Admin-entered approved list price")
        if st.form_submit_button("Save rate"):
            def _num(text: str) -> Decimal | None:
                text = (text or "").strip()
                if not text:
                    return None
                try:
                    return Decimal(text)
                except InvalidOperation as exc:
                    raise ValueError(f"Invalid number: {text}") from exc

            try:
                upsert_model_price(
                    provider=provider.strip() or "openai",
                    model=model.strip(),
                    input_per_million=_num(input_rate),
                    output_per_million=_num(output_rate),
                    cached_input_per_million=_num(cached_rate),
                    embedding_per_million=_num(embed_rate),
                    source_note=note,
                )
                st.success("Saved.")
            except Exception as exc:
                st.error(str(exc))
    for row in list_prices():
        st.caption(
            f"{row['provider']}/{row['model']}: in={row.get('input_per_million')} "
            f"out={row.get('output_per_million')} cached={row.get('cached_input_per_million')} "
            f"embed={row.get('embedding_per_million')}"
        )


def _render_astra_publish() -> None:
    """Super Admin only. publish_chat_config checks the role again on the server."""
    from utils.llm_prompts import OPENAI_DEFAULT_MODEL, OPENAI_PRO_MODEL
    from utils.model_settings import astra_is_published, publish_chat_config

    require_super_admin()
    st.subheader("Chat model")
    if astra_is_published():
        st.caption(f"Astra ({OPENAI_PRO_MODEL}) is published for every user.")
        if st.button("Use standard models", key="admin_unpublish_astra"):
            publish_chat_config(OPENAI_DEFAULT_MODEL, "low")
            st.rerun()
        return
    st.caption("Users choose Sol or Terra. Publish Astra to switch every user to Astra.")
    if st.button("Publish Astra", key="admin_publish_astra"):
        publish_chat_config(OPENAI_PRO_MODEL, "low")
        st.rerun()


def render_admin_home() -> None:
    actor = _actor()
    st.caption(f"Signed in as {actor.get('email')} · admin access is re-checked on every action.")
    if is_super_admin(actor):
        _render_astra_publish()
    tabs = ["Departments", "Projects", "Documents", "Jobs"]
    if is_super_admin(actor):
        tabs.extend(["Permissions", "Pricing"])
    panels = st.tabs(tabs)
    with panels[0]:
        render_admin_departments()
    with panels[1]:
        render_admin_projects()
    with panels[2]:
        render_admin_documents()
    with panels[3]:
        render_admin_jobs()
    if is_super_admin(actor):
        with panels[4]:
            render_admin_permissions()
        with panels[5]:
            render_admin_pricing()
