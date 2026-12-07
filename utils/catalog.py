"""Department / project / catalog-document CRUD with server-side authorization."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from psycopg2.extras import RealDictCursor
from psycopg2.extensions import Binary

from utils.audit import write_audit
from utils.db_schema import ensure_app_schema, tables
from utils.identity import (
    AuthorizationError,
    can_manage_department,
    can_manage_project,
    is_super_admin,
    require_admin,
)
from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection
from utils.vector_store import file_hash as pdf_content_hash

STATUS_ACTIVE = "active"
STATUS_INACTIVE = "inactive"
STATUS_ARCHIVED = "archived"
LIFECYCLE_UPLOADED = "uploaded"
LIFECYCLE_PROCESSING = "processing"
LIFECYCLE_PROCESSED = "processed"
LIFECYCLE_FAILED = "failed"
LIFECYCLE_ARCHIVED = "archived"
LIFECYCLE_DELETING = "deleting"
STATUS_DELETING = "deleting"
PUBLICATION_UNPUBLISHED = "unpublished"
PUBLICATION_PUBLISHED = "published"
MAX_PDF_BYTES = 200 * 1024 * 1024
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ ()+-]+")


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the Neon database.")
    return conn


def sanitize_filename(name: str) -> str:
    raw = Path(name or "").name.strip()
    if not raw:
        raise ValueError("Filename is empty.")
    cleaned = SAFE_FILENAME_RE.sub("_", raw).strip(" ._")
    if not cleaned.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")
    if cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise ValueError("Unsafe filename.")
    return cleaned[:180]


def validate_pdf_upload(filename: str, data: bytes) -> str:
    display = sanitize_filename(filename)
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(
            f"File exceeds the {MAX_PDF_BYTES // (1024 * 1024)} MB storage limit."
        )
    if not data[:8].startswith(b"%PDF"):
        raise ValueError("File is not a PDF.")
    return display


def _rows(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    ensure_app_schema()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def _one(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    found = _rows(sql, params)
    return found[0] if found else None


def _exec(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    ensure_app_schema()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone() if cur.description else None
        conn.commit()
        return dict(row) if row else None
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def list_departments(*, include_archived: bool = False, for_admin: bool = False) -> list[dict[str, Any]]:
    t = tables()
    clause = "" if include_archived else f"WHERE status = '{STATUS_ACTIVE}'"
    rows = _rows(
        f"""SELECT * FROM "{t['departments']}" {clause} ORDER BY lower(name)"""
    )
    if not for_admin:
        return rows
    return [r for r in rows if can_manage_department(str(r["id"]))]


def get_department(department_id: str) -> dict[str, Any] | None:
    t = tables()
    return _one(f"""SELECT * FROM "{t['departments']}" WHERE id = %s""", (department_id,))


def create_department(actor: dict[str, Any], name: str, description: str = "") -> dict[str, Any]:
    require_admin()
    from utils.identity import admin_scopes

    if not is_super_admin(actor) and not any(
        r.get("scope_type") == "all" for r in admin_scopes(actor)
    ):
        raise AuthorizationError("Only Super Admins or unscoped admins can create departments.")
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("Department name is required.")
    t = tables()
    try:
        row = _exec(
            f"""INSERT INTO "{t['departments']}" (name, description, created_by)
                VALUES (%s, %s, %s) RETURNING *""",
            (cleaned, (description or "").strip() or None, actor.get("id")),
        )
    except Exception as exc:
        write_audit(action="department.create", result="error", actor=actor, metadata={"error": str(exc)[:200]})
        if "unique" in str(exc).lower():
            raise ValueError("A department with this name already exists.") from exc
        raise
    write_audit(
        action="department.create",
        result="success",
        actor=actor,
        resource_type="department",
        resource_id=str(row["id"]),
        metadata={"name": cleaned},
    )
    return row


def update_department(
    actor: dict[str, Any],
    department_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    require_admin()
    if not can_manage_department(department_id, actor):
        write_audit(action="department.update", result="denied", actor=actor, resource_id=department_id)
        raise AuthorizationError("You cannot manage this department.")
    current = get_department(department_id)
    if not current:
        raise ValueError("Department not found.")
    new_name = current["name"] if name is None else name.strip()
    new_desc = current["description"] if description is None else (description.strip() or None)
    new_status = current["status"] if status is None else status
    if new_status not in {STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED}:
        raise ValueError("Invalid department status.")
    t = tables()
    row = _exec(
        f"""UPDATE "{t['departments']}"
            SET name = %s, description = %s, status = %s, updated_at = now()
            WHERE id = %s RETURNING *""",
        (new_name, new_desc, new_status, department_id),
    )
    write_audit(
        action="department.update",
        result="success",
        actor=actor,
        resource_type="department",
        resource_id=department_id,
        metadata={"status": new_status},
    )
    return row


def list_projects(
    department_id: str,
    *,
    include_archived: bool = False,
    for_admin: bool = False,
) -> list[dict[str, Any]]:
    t = tables()
    clause = "AND status = %s" if not include_archived else ""
    params: tuple = (department_id,) if include_archived else (department_id, STATUS_ACTIVE)
    rows = _rows(
        f"""SELECT * FROM "{t['projects']}"
            WHERE department_id = %s {clause}
            ORDER BY lower(name)""",
        params,
    )
    if not for_admin:
        return rows
    return [r for r in rows if can_manage_project(str(r["id"]), department_id)]


def get_project(project_id: str) -> dict[str, Any] | None:
    t = tables()
    return _one(
        f"""SELECT p.*, d.name AS department_name, d.status AS department_status
            FROM "{t['projects']}" p
            JOIN "{t['departments']}" d ON d.id = p.department_id
            WHERE p.id = %s""",
        (project_id,),
    )


def create_project(
    actor: dict[str, Any],
    department_id: str,
    name: str,
    *,
    project_number: str = "",
    description: str = "",
) -> dict[str, Any]:
    require_admin()
    if not can_manage_department(department_id, actor):
        write_audit(action="project.create", result="denied", actor=actor, resource_id=department_id)
        raise AuthorizationError("You cannot create projects in this department.")
    dept = get_department(department_id)
    if not dept or dept.get("status") != STATUS_ACTIVE:
        raise ValueError("Department is not active.")
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("Project name is required.")
    t = tables()
    try:
        row = _exec(
            f"""INSERT INTO "{t['projects']}"
                (department_id, name, project_number, description, created_by)
                VALUES (%s, %s, %s, %s, %s) RETURNING *""",
            (
                department_id,
                cleaned,
                (project_number or "").strip() or None,
                (description or "").strip() or None,
                actor.get("id"),
            ),
        )
    except Exception as exc:
        if "unique" in str(exc).lower():
            raise ValueError("A project with this name already exists in the department.") from exc
        raise
    write_audit(
        action="project.create",
        result="success",
        actor=actor,
        resource_type="project",
        resource_id=str(row["id"]),
        scope=department_id,
        metadata={"name": cleaned},
    )
    return row


def update_project(
    actor: dict[str, Any],
    project_id: str,
    *,
    name: str | None = None,
    project_number: str | None = None,
    description: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    current = get_project(project_id)
    if not current:
        raise ValueError("Project not found.")
    require_admin()
    if not can_manage_project(project_id, str(current["department_id"]), actor):
        write_audit(action="project.update", result="denied", actor=actor, resource_id=project_id)
        raise AuthorizationError("You cannot manage this project.")
    new_name = current["name"] if name is None else name.strip()
    new_num = current["project_number"] if project_number is None else (project_number.strip() or None)
    new_desc = current["description"] if description is None else (description.strip() or None)
    new_status = current["status"] if status is None else status
    if new_status not in {STATUS_ACTIVE, STATUS_INACTIVE, STATUS_ARCHIVED}:
        raise ValueError("Invalid project status.")
    t = tables()
    row = _exec(
        f"""UPDATE "{t['projects']}"
            SET name = %s, project_number = %s, description = %s, status = %s, updated_at = now()
            WHERE id = %s RETURNING *""",
        (new_name, new_num, new_desc, new_status, project_id),
    )
    write_audit(
        action="project.update",
        result="success",
        actor=actor,
        resource_type="project",
        resource_id=project_id,
        metadata={"status": new_status},
    )
    return row


def list_catalog_documents(
    project_id: str,
    *,
    published_only: bool = False,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    t = tables()
    clauses = ["d.project_id = %s"]
    params: list[Any] = [project_id]
    if published_only:
        clauses.append("d.publication_status = %s")
        clauses.append("d.lifecycle_status = %s")
        params.extend([PUBLICATION_PUBLISHED, LIFECYCLE_PROCESSED])
    if not include_archived:
        clauses.append("d.lifecycle_status <> %s")
        params.append(LIFECYCLE_ARCHIVED)
    where = " AND ".join(clauses)
    return _rows(
        f"""SELECT d.*, v.page_count, v.file_size_bytes, v.content_hash,
                   v.vector_document_id, v.version_number, v.created_at AS version_created_at
            FROM "{t['catalog_documents']}" d
            LEFT JOIN "{t['document_versions']}" v ON v.id = d.current_version_id
            WHERE {where}
            ORDER BY lower(d.display_filename)""",
        tuple(params),
    )


def get_catalog_document(document_id: str) -> dict[str, Any] | None:
    t = tables()
    return _one(
        f"""SELECT d.*, p.department_id, p.name AS project_name, p.status AS project_status,
                   dept.name AS department_name, dept.status AS department_status,
                   v.page_count, v.file_size_bytes, v.content_hash, v.blob_id,
                   v.vector_document_id, v.version_number, v.embedding_model, v.chunk_count
            FROM "{t['catalog_documents']}" d
            JOIN "{t['projects']}" p ON p.id = d.project_id
            JOIN "{t['departments']}" dept ON dept.id = p.department_id
            LEFT JOIN "{t['document_versions']}" v ON v.id = d.current_version_id
            WHERE d.id = %s""",
        (document_id,),
    )


def get_published_document_for_user(document_id: str) -> dict[str, Any]:
    """Published + processed document, or raise. Regular-user access path."""
    doc = get_catalog_document(document_id)
    if not doc:
        raise AuthorizationError("Document not found.")
    if doc.get("department_status") != STATUS_ACTIVE or doc.get("project_status") != STATUS_ACTIVE:
        raise AuthorizationError("This document's project is not available.")
    if doc.get("lifecycle_status") != LIFECYCLE_PROCESSED:
        raise AuthorizationError("This document is not ready.")
    if doc.get("publication_status") != PUBLICATION_PUBLISHED:
        raise AuthorizationError("This document is not published.")
    if not doc.get("vector_document_id") or not doc.get("blob_id"):
        raise AuthorizationError("This document is missing processed assets.")
    return doc


def get_version_evidence_row(version_id: str) -> dict[str, Any] | None:
    """Version plus current publication. Missing row means the source was deleted."""
    if not version_id:
        return None
    t = tables()
    return _one(
        f"""SELECT v.id, v.document_id, v.blob_id, v.version_number,
                   d.display_filename, d.publication_status, d.lifecycle_status,
                   p.status AS project_status
            FROM "{t['document_versions']}" v
            JOIN "{t['catalog_documents']}" d ON d.id = v.document_id
            JOIN "{t['projects']}" p ON p.id = d.project_id
            WHERE v.id = %s""",
        (version_id,),
    )


def get_blob_bytes(blob_id: str) -> bytes | None:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT bytes FROM "{t['document_blobs']}" WHERE id = %s""",
                (blob_id,),
            )
            row = cur.fetchone()
        return bytes(row[0]) if row else None
    finally:
        _return_connection(conn)


def upsert_blob(pdf_bytes: bytes) -> dict[str, Any]:
    digest = pdf_content_hash(pdf_bytes)
    t = tables()
    existing = _one(
        f"""SELECT id, content_hash, byte_size, created_at FROM "{t['document_blobs']}"
            WHERE content_hash = %s""",
        (digest,),
    )
    if existing:
        return existing
    row = _exec(
        f"""INSERT INTO "{t['document_blobs']}" (content_hash, bytes, byte_size)
            VALUES (%s, %s, %s)
            ON CONFLICT (content_hash) DO UPDATE SET content_hash = EXCLUDED.content_hash
            RETURNING id, content_hash, byte_size, created_at""",
        (digest, Binary(pdf_bytes), len(pdf_bytes)),
    )
    return row


def _next_version_number(document_id: str) -> int:
    t = tables()
    row = _one(
        f"""SELECT COALESCE(max(version_number), 0) AS n
            FROM "{t['document_versions']}" WHERE document_id = %s""",
        (document_id,),
    )
    return int((row or {}).get("n") or 0) + 1


def create_document_with_upload(
    actor: dict[str, Any],
    project_id: str,
    filename: str,
    pdf_bytes: bytes,
) -> dict[str, Any]:
    """Store the original PDF, create catalog + version rows, and enqueue processing."""
    require_admin()
    project = get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    if not can_manage_project(project_id, str(project["department_id"]), actor):
        write_audit(action="document.upload", result="denied", actor=actor, resource_id=project_id)
        raise AuthorizationError("You cannot upload to this project.")
    if project.get("status") != STATUS_ACTIVE:
        raise ValueError("Project is not active.")
    display = validate_pdf_upload(filename, pdf_bytes)
    blob = upsert_blob(pdf_bytes)
    digest = blob["content_hash"]
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['catalog_documents']}"
                    (project_id, display_filename, lifecycle_status, publication_status, created_by)
                    VALUES (%s, %s, %s, %s, %s) RETURNING *""",
                (project_id, display, LIFECYCLE_UPLOADED, PUBLICATION_UNPUBLISHED, actor.get("id")),
            )
            doc = dict(cur.fetchone())
            version_no = 1
            cur.execute(
                f"""INSERT INTO "{t['document_versions']}"
                    (document_id, version_number, content_hash, blob_id, file_size_bytes, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
                (doc["id"], version_no, digest, blob["id"], len(pdf_bytes), actor.get("id")),
            )
            version = dict(cur.fetchone())
            cur.execute(
                f"""UPDATE "{t['catalog_documents']}"
                    SET current_version_id = %s, updated_at = now() WHERE id = %s""",
                (version["id"], doc["id"]),
            )
            job_id = str(uuid4())
            cur.execute(
                f"""INSERT INTO "{t['document_processing']}"
                    (version_id, job_id, status, actor_user_id)
                    VALUES (%s, %s, %s, %s) RETURNING *""",
                (version["id"], job_id, "pending", actor.get("id")),
            )
            job = dict(cur.fetchone())
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)
    write_audit(
        action="document.upload",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=str(doc["id"]),
        scope=project_id,
        metadata={"filename": display, "bytes": len(pdf_bytes), "hash": digest[:12]},
    )
    return {"document": doc, "version": version, "job": job, "reused_blob": blob["byte_size"] != len(pdf_bytes)}


def replace_document_file(
    actor: dict[str, Any],
    document_id: str,
    filename: str,
    pdf_bytes: bytes,
) -> dict[str, Any]:
    doc = get_catalog_document(document_id)
    if not doc:
        raise ValueError("Document not found.")
    require_admin()
    if not can_manage_project(str(doc["project_id"]), str(doc["department_id"]), actor):
        raise AuthorizationError("You cannot replace this document.")
    display = validate_pdf_upload(filename, pdf_bytes)
    blob = upsert_blob(pdf_bytes)
    version_no = _next_version_number(document_id)
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['document_versions']}"
                    (document_id, version_number, content_hash, blob_id, file_size_bytes, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
                (document_id, version_no, blob["content_hash"], blob["id"], len(pdf_bytes), actor.get("id")),
            )
            version = dict(cur.fetchone())
            cur.execute(
                f"""UPDATE "{t['catalog_documents']}"
                    SET display_filename = %s, current_version_id = %s,
                        lifecycle_status = %s, publication_status = %s, updated_at = now()
                    WHERE id = %s RETURNING *""",
                (display, version["id"], LIFECYCLE_UPLOADED, PUBLICATION_UNPUBLISHED, document_id),
            )
            updated = dict(cur.fetchone())
            cur.execute(
                f"""INSERT INTO "{t['document_processing']}"
                    (version_id, job_id, status, actor_user_id)
                    VALUES (%s, %s, %s, %s) RETURNING *""",
                (version["id"], str(uuid4()), "pending", actor.get("id")),
            )
            job = dict(cur.fetchone())
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)
    write_audit(
        action="document.replace",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=document_id,
        metadata={"version": version_no, "filename": display},
    )
    return {"document": updated, "version": version, "job": job}


def set_publication(actor: dict[str, Any], document_id: str, published: bool) -> dict[str, Any]:
    doc = get_catalog_document(document_id)
    if not doc:
        raise ValueError("Document not found.")
    require_admin()
    if not can_manage_project(str(doc["project_id"]), str(doc["department_id"]), actor):
        write_audit(action="document.publish", result="denied", actor=actor, resource_id=document_id)
        raise AuthorizationError("You cannot change publication for this document.")
    if published:
        if doc.get("lifecycle_status") != LIFECYCLE_PROCESSED:
            raise ValueError("Only successfully processed documents can be published.")
        if not doc.get("vector_document_id") or not doc.get("blob_id"):
            raise ValueError("Processed assets are missing; retry processing first.")
        status = PUBLICATION_PUBLISHED
    else:
        status = PUBLICATION_UNPUBLISHED
    t = tables()
    row = _exec(
        f"""UPDATE "{t['catalog_documents']}"
            SET publication_status = %s, updated_at = now()
            WHERE id = %s RETURNING *""",
        (status, document_id),
    )
    write_audit(
        action="document.publish" if published else "document.unpublish",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=document_id,
    )
    return row


def archive_document(actor: dict[str, Any], document_id: str) -> dict[str, Any]:
    doc = get_catalog_document(document_id)
    if not doc:
        raise ValueError("Document not found.")
    require_admin()
    if not can_manage_project(str(doc["project_id"]), str(doc["department_id"]), actor):
        raise AuthorizationError("You cannot archive this document.")
    t = tables()
    row = _exec(
        f"""UPDATE "{t['catalog_documents']}"
            SET lifecycle_status = %s, publication_status = %s, updated_at = now()
            WHERE id = %s RETURNING *""",
        (LIFECYCLE_ARCHIVED, PUBLICATION_UNPUBLISHED, document_id),
    )
    write_audit(
        action="document.archive",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=document_id,
    )
    return row


def set_document_lifecycle(document_id: str, status: str) -> None:
    t = tables()
    _exec(
        f"""UPDATE "{t['catalog_documents']}"
            SET lifecycle_status = %s, updated_at = now() WHERE id = %s RETURNING id""",
        (status, document_id),
    )


def update_version_index(
    version_id: str,
    *,
    vector_document_id: str,
    page_count: int,
    chunk_count: int,
    embedding_model: str,
    embedding_dims: int,
) -> None:
    t = tables()
    _exec(
        f"""UPDATE "{t['document_versions']}"
            SET vector_document_id = %s, page_count = %s, chunk_count = %s,
                embedding_model = %s, embedding_dims = %s
            WHERE id = %s RETURNING id""",
        (vector_document_id, page_count, chunk_count, embedding_model, embedding_dims, version_id),
    )


def find_ready_vector_for_hash(content_hash: str) -> dict[str, Any] | None:
    """Reuse a ready vector index for this file hash without granting catalog access."""
    t = tables()
    return _one(
        f"""SELECT v.vector_document_id, v.page_count, v.chunk_count, v.embedding_model, v.embedding_dims
            FROM "{t['document_versions']}" v
            WHERE v.content_hash = %s AND v.vector_document_id IS NOT NULL
            ORDER BY v.created_at DESC LIMIT 1""",
        (content_hash,),
    )


def list_processing_jobs(limit: int = 50) -> list[dict[str, Any]]:
    t = tables()
    return _rows(
        f"""SELECT j.*, d.display_filename, d.id AS catalog_document_id, p.name AS project_name
            FROM "{t['document_processing']}" j
            JOIN "{t['document_versions']}" v ON v.id = j.version_id
            JOIN "{t['catalog_documents']}" d ON d.id = v.document_id
            JOIN "{t['projects']}" p ON p.id = d.project_id
            ORDER BY j.created_at DESC
            LIMIT %s""",
        (limit,),
    )


def get_job(job_id: str) -> dict[str, Any] | None:
    t = tables()
    return _one(
        f"""SELECT j.*, v.document_id, v.content_hash, v.blob_id, v.id AS version_pk,
                   d.display_filename, d.project_id
            FROM "{t['document_processing']}" j
            JOIN "{t['document_versions']}" v ON v.id = j.version_id
            JOIN "{t['catalog_documents']}" d ON d.id = v.document_id
            WHERE j.job_id = %s OR j.id::text = %s""",
        (job_id, job_id),
    )
