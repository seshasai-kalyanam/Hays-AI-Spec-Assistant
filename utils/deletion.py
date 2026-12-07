"""Permanent Super Admin deletion for one document or one project.

Audit logs, AI usage, and saved collection text are kept. Live files, vectors,
and catalog rows are removed. Shared blobs and vector rows stay while another
version still references them.
"""

from __future__ import annotations

from typing import Any

from psycopg2.extras import Json, RealDictCursor

from utils.audit import write_audit
from utils.catalog import (
    LIFECYCLE_DELETING,
    PUBLICATION_UNPUBLISHED,
    STATUS_DELETING,
    get_project,
)
from utils.db_schema import ensure_app_schema, tables
from utils.identity import AuthorizationError, require_super_admin
from utils.neon_utils import _return_connection, _safe_rollback, get_chat_threads_table_name, get_neon_connection


def ids_without_live_references(candidate_ids: list[str], referenced_ids: set[str]) -> list[str]:
    """Ids that are safe to remove. Referenced or blank ids are kept."""
    safe: list[str] = []
    seen: set[str] = set()
    for item in candidate_ids:
        if not item or item in referenced_ids or item in seen:
            continue
        seen.add(item)
        safe.append(item)
    return safe


def document_impact(document_id: str) -> dict[str, Any]:
    ensure_app_schema()
    t = tables()
    row = _one(
        f"""SELECT d.id, d.display_filename, d.lifecycle_status, d.project_id,
                   count(v.id) AS version_count
            FROM "{t['catalog_documents']}" d
            LEFT JOIN "{t['document_versions']}" v ON v.document_id = d.id
            WHERE d.id = %s
            GROUP BY d.id""",
        (document_id,),
    )
    if not row:
        return {"found": False, "document_count": 0, "version_count": 0, "label": "Already deleted"}
    return {
        "found": True,
        "label": row.get("display_filename") or "Document",
        "document_count": 1,
        "version_count": int(row.get("version_count") or 0),
        "lifecycle_status": row.get("lifecycle_status"),
        "project_id": str(row.get("project_id")),
    }


def project_impact(project_id: str) -> dict[str, Any]:
    ensure_app_schema()
    project = get_project(project_id)
    if not project:
        return {"found": False, "document_count": 0, "version_count": 0, "label": "Already deleted"}
    t = tables()
    row = _one(
        f"""SELECT count(DISTINCT d.id) AS document_count, count(v.id) AS version_count
            FROM "{t['catalog_documents']}" d
            LEFT JOIN "{t['document_versions']}" v ON v.document_id = d.id
            WHERE d.project_id = %s""",
        (project_id,),
    ) or {}
    return {
        "found": True,
        "label": project.get("name") or "Project",
        "document_count": int(row.get("document_count") or 0),
        "version_count": int(row.get("version_count") or 0),
    }


def permanently_delete_document(document_id: str) -> dict[str, Any]:
    """Hide the document, then delete its live assets. Safe to call again."""
    actor = _authorize("document", document_id)
    impact = document_impact(document_id)
    if not impact["found"]:
        _finish_job(actor, "document", document_id, "completed", {"note": "already deleted"})
        return {"ok": True, "already_deleted": True, "counts": {}}
    job_id = _start_job(actor, "document", document_id, impact)
    try:
        counts = _delete_documents(actor, [document_id])
        _finish_job(actor, "document", document_id, "completed", counts, job_id=job_id)
        write_audit(
            action="document.delete",
            result="success",
            actor=actor,
            resource_type="document",
            resource_id=document_id,
            scope="permanent",
            metadata=counts,
        )
        return {"ok": True, "counts": counts}
    except Exception as exc:
        _finish_job(actor, "document", document_id, "failed", {"error": str(exc)}, job_id=job_id)
        write_audit(
            action="document.delete",
            result="failed",
            actor=actor,
            resource_type="document",
            resource_id=document_id,
            scope="permanent",
            metadata={"error": str(exc)[:500]},
        )
        raise


def permanently_delete_project(project_id: str) -> dict[str, Any]:
    """Delete the project and every document version under it, including failed uploads."""
    actor = _authorize("project", project_id)
    impact = project_impact(project_id)
    if not impact["found"]:
        _finish_job(actor, "project", project_id, "completed", {"note": "already deleted"})
        return {"ok": True, "already_deleted": True, "counts": {}}
    job_id = _start_job(actor, "project", project_id, impact)
    try:
        _exec(
            f"""UPDATE "{tables()['projects']}"
                SET status = %s, updated_at = now() WHERE id = %s""",
            (STATUS_DELETING, project_id),
        )
        document_ids = [
            str(row["id"])
            for row in _rows(
                f"""SELECT id FROM "{tables()['catalog_documents']}" WHERE project_id = %s""",
                (project_id,),
            )
        ]
        counts = _delete_documents(actor, document_ids)
        _exec(f"""DELETE FROM "{tables()['projects']}" WHERE id = %s""", (project_id,))
        counts["projects"] = 1
        _finish_job(actor, "project", project_id, "completed", counts, job_id=job_id)
        write_audit(
            action="project.delete",
            result="success",
            actor=actor,
            resource_type="project",
            resource_id=project_id,
            scope="permanent",
            metadata=counts,
        )
        return {"ok": True, "counts": counts}
    except Exception as exc:
        _finish_job(actor, "project", project_id, "failed", {"error": str(exc)}, job_id=job_id)
        write_audit(
            action="project.delete",
            result="failed",
            actor=actor,
            resource_type="project",
            resource_id=project_id,
            scope="permanent",
            metadata={"error": str(exc)[:500]},
        )
        raise


def _authorize(target_type: str, target_id: str) -> dict[str, Any]:
    try:
        return require_super_admin()
    except AuthorizationError:
        write_audit(
            action=f"{target_type}.delete",
            result="denied",
            resource_type=target_type,
            resource_id=target_id,
            scope="permanent",
        )
        raise


def _delete_documents(actor: dict[str, Any], document_ids: list[str]) -> dict[str, int]:
    """Block access, drop live rows, then drop unreferenced blobs and vectors."""
    del actor
    if not document_ids:
        return {"documents": 0, "blobs": 0, "vectors": 0}
    t = tables()
    conn = _connect()
    hashes: list[str] = []
    vector_ids: list[str] = []
    blob_ids: list[str] = []
    version_ids: list[str] = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE "{t['catalog_documents']}"
                    SET lifecycle_status = %s, publication_status = %s, updated_at = now()
                    WHERE id = ANY(%s::uuid[])""",
                (LIFECYCLE_DELETING, PUBLICATION_UNPUBLISHED, document_ids),
            )
            cur.execute(
                f"""UPDATE "{t['document_processing']}" j
                    SET status = 'cancelled', finished_at = now(), heartbeat_at = now(),
                        progress_message = 'Cancelled because the document is being deleted'
                    FROM "{t['document_versions']}" v
                    WHERE v.id = j.version_id AND v.document_id = ANY(%s::uuid[])
                      AND j.status IN ('pending', 'processing')""",
                (document_ids,),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        _return_connection(conn)
        raise

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT v.id::text, v.blob_id::text, v.vector_document_id::text, v.content_hash
                    FROM "{t['document_versions']}" v
                    WHERE v.document_id = ANY(%s::uuid[])""",
                (document_ids,),
            )
            for version_id, blob_id, vector_id, content_hash in cur.fetchall():
                version_ids.append(version_id)
                if blob_id:
                    blob_ids.append(blob_id)
                if vector_id:
                    vector_ids.append(vector_id)
                if content_hash:
                    hashes.append(content_hash)
            if version_ids:
                cur.execute(
                    f"""UPDATE "{t['ai_usage']}"
                        SET processing_job_ref = COALESCE(processing_job_ref, processing_job_id::text),
                            processing_job_id = NULL
                        WHERE processing_job_id IN (
                            SELECT id FROM "{t['document_processing']}"
                            WHERE version_id = ANY(%s::uuid[])
                        )""",
                    (version_ids,),
                )
            cur.execute(
                f"""UPDATE "{get_chat_threads_table_name()}"
                    SET catalog_document_id = NULL
                    WHERE catalog_document_id = ANY(%s::uuid[])""",
                (document_ids,),
            )
            if version_ids:
                cur.execute(
                    f"""UPDATE "{get_chat_threads_table_name()}"
                        SET document_version_id = NULL
                        WHERE document_version_id = ANY(%s::uuid[])""",
                    (version_ids,),
                )
            cur.execute(
                f"""DELETE FROM "{t['catalog_documents']}" WHERE id = ANY(%s::uuid[])""",
                (document_ids,),
            )
            documents_deleted = cur.rowcount
            deletable_blobs: list[str] = []
            if blob_ids:
                cur.execute(
                    f"""SELECT id::text FROM "{t['document_blobs']}"
                        WHERE id = ANY(%s::uuid[])
                          AND NOT EXISTS (
                            SELECT 1 FROM "{t['document_versions']}" v WHERE v.blob_id = "{t['document_blobs']}".id
                          )""",
                    (blob_ids,),
                )
                deletable_blobs = ids_without_live_references([row[0] for row in cur.fetchall()], set())
            if deletable_blobs:
                cur.execute(
                    f"""DELETE FROM "{t['document_blobs']}" WHERE id = ANY(%s::uuid[])""",
                    (deletable_blobs,),
                )
            blobs_deleted = len(deletable_blobs)
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)

    vectors_deleted = _delete_unreferenced_vectors(vector_ids, hashes)
    return {
        "documents": documents_deleted,
        "blobs": blobs_deleted,
        "vectors": vectors_deleted,
        "versions": len(version_ids),
    }


def _delete_unreferenced_vectors(vector_ids: list[str], hashes: list[str]) -> int:
    from utils.vector_store import _tables as vector_tables
    from utils.vector_store import ensure_vector_schema

    ensure_vector_schema()
    vt = vector_tables()
    t = tables()
    conn = _connect()
    try:
        if not vector_ids and not hashes:
            _safe_rollback(conn)
            return 0
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id::text FROM "{vt['documents']}"
                    WHERE id = ANY(%s::uuid[]) OR file_hash = ANY(%s)""",
                (vector_ids or ["00000000-0000-0000-0000-000000000000"], hashes or ["__none__"]),
            )
            candidates = [row[0] for row in cur.fetchall()]
            cur.execute(
                f"""SELECT DISTINCT vector_document_id::text
                    FROM "{t['document_versions']}"
                    WHERE vector_document_id IS NOT NULL"""
            )
            referenced = {row[0] for row in cur.fetchall()}
            deletable = ids_without_live_references(candidates, referenced)
            if not deletable:
                _safe_rollback(conn)
                return 0
            cur.execute(
                f"""DELETE FROM "{vt['documents']}" WHERE id = ANY(%s::uuid[])""",
                (deletable,),
            )
            deleted = cur.rowcount
        conn.commit()
        return deleted
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _start_job(actor: dict[str, Any], target_type: str, target_id: str, summary: dict[str, Any]) -> str:
    t = tables()
    row = _one(
        f"""INSERT INTO "{t['deletion_jobs']}"
            (target_type, target_id, status, actor_user_id, summary)
            VALUES (%s, %s, 'running', %s, %s)
            RETURNING id""",
        (target_type, target_id, actor.get("id"), Json(summary)),
    )
    return str(row["id"])


def _finish_job(
    actor: dict[str, Any],
    target_type: str,
    target_id: str,
    status: str,
    counts: dict[str, Any],
    job_id: str | None = None,
) -> None:
    del actor, target_type, target_id
    if not job_id:
        return
    _exec(
        f"""UPDATE "{tables()['deletion_jobs']}"
            SET status = %s, counts = %s, error_text = %s, updated_at = now()
            WHERE id = %s""",
        (status, Json(counts), counts.get("error"), job_id),
    )


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the database.")
    return conn


def _one(sql: str, params: tuple) -> dict[str, Any] | None:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else None
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _rows(sql: str, params: tuple) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        _return_connection(conn)


def _exec(sql: str, params: tuple) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)
