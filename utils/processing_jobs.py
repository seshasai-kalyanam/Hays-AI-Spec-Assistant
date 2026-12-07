"""Durable document-processing jobs. Status lives in Neon; work runs in this process.

Streamlit Cloud has no worker queue. Jobs survive browser close as rows. A live
Python process (this admin session, or the next one) claims pending/stalled jobs
with SKIP LOCKED, writes heartbeats, and can be retried after failure.
"""

from __future__ import annotations

from typing import Any, Callable
from uuid import uuid4

from psycopg2.extras import RealDictCursor

from utils.audit import write_audit
from utils.catalog import (
    LIFECYCLE_DELETING,
    LIFECYCLE_FAILED,
    LIFECYCLE_PROCESSED,
    LIFECYCLE_PROCESSING,
    LIFECYCLE_UPLOADED,
    find_ready_vector_for_hash,
    get_blob_bytes,
    get_catalog_document,
    set_document_lifecycle,
    update_version_index,
)
from utils.db_schema import ensure_app_schema, tables
from utils.identity import AuthorizationError, can_manage_project, require_admin
from utils.llm_prompts import OPENAI_EMBEDDING_DIMENSIONS, OPENAI_EMBEDDING_MODEL
from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection
from utils.openai_client import get_cached_openai_client
from utils.vector_store import find_ready_document, ingest_pdf

STALL_SECONDS = 300
ProgressFn = Callable[[str, float], None]


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the Neon database.")
    return conn


def update_job(
    job_pk: str,
    *,
    status: str | None = None,
    progress_fraction: float | None = None,
    progress_message: str | None = None,
    error_text: str | None = None,
    processing_cost_usd: float | None = None,
    heartbeat: bool = True,
) -> None:
    t = tables()
    sets = ["heartbeat_at = now()"] if heartbeat else []
    params: list[Any] = []
    if status is not None:
        sets.append("status = %s")
        params.append(status)
        if status == "processing":
            sets.append("started_at = COALESCE(started_at, now())")
        if status in {"processed", "failed", "cancelled"}:
            sets.append("finished_at = now()")
    if progress_fraction is not None:
        sets.append("progress_fraction = %s")
        params.append(progress_fraction)
    if progress_message is not None:
        sets.append("progress_message = %s")
        params.append(progress_message)
    if error_text is not None:
        sets.append("error_text = %s")
        params.append(error_text[:2000])
    if processing_cost_usd is not None:
        sets.append("processing_cost_usd = %s")
        params.append(processing_cost_usd)
    if not sets:
        return
    params.append(job_pk)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE "{t['document_processing']}" SET {", ".join(sets)} WHERE id = %s""",
                tuple(params),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def claim_next_job(*, include_processing: bool = False) -> dict[str, Any] | None:
    """Atomically claim one pending or stalled job.

    ``include_processing`` reclaims jobs left at 0% after a browser rerun.
    """
    ensure_app_schema()
    t = tables()
    if include_processing:
        where = "status IN ('pending', 'processing')"
    else:
        where = (
            f"status = 'pending' OR (status = 'processing' "
            f"AND COALESCE(heartbeat_at, created_at) < now() - interval '{STALL_SECONDS} seconds')"
        )
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""
                WITH next_job AS (
                    SELECT id FROM "{t['document_processing']}"
                    WHERE {where}
                    AND NOT EXISTS (
                        SELECT 1
                        FROM "{t['document_versions']}" v
                        JOIN "{t['catalog_documents']}" d ON d.id = v.document_id
                        WHERE v.id = "{t['document_processing']}".version_id
                          AND d.lifecycle_status = '{LIFECYCLE_DELETING}'
                    )
                    ORDER BY created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE "{t['document_processing']}" j
                SET status = 'processing',
                    attempts = j.attempts + 1,
                    started_at = COALESCE(j.started_at, now()),
                    heartbeat_at = now(),
                    progress_message = 'Claimed processing job'
                FROM next_job
                WHERE j.id = next_job.id
                RETURNING j.*
                """
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else None
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def enqueue_retry(actor: dict[str, Any], job_id: str) -> dict[str, Any]:
    require_admin()
    from utils.catalog import get_job

    job = get_job(job_id)
    if not job:
        raise ValueError("Job not found.")
    doc = get_catalog_document(str(job["document_id"]))
    if not doc or not can_manage_project(str(doc["project_id"]), str(doc["department_id"]), actor):
        raise AuthorizationError("You cannot retry this job.")
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['document_processing']}"
                    (version_id, job_id, status, actor_user_id)
                    VALUES (%s, %s, 'pending', %s) RETURNING *""",
                (job["version_id"], str(uuid4()), actor.get("id")),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)
    set_document_lifecycle(str(job["document_id"]), LIFECYCLE_UPLOADED)
    write_audit(
        action="document.retry",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=str(job["document_id"]),
    )
    return row


def _load_job_context(job: dict[str, Any]) -> dict[str, Any]:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT v.*, d.display_filename, d.id AS catalog_document_id, d.project_id
                    FROM "{t['document_versions']}" v
                    JOIN "{t['catalog_documents']}" d ON d.id = v.document_id
                    WHERE v.id = %s""",
                (job["version_id"],),
            )
            row = cur.fetchone()
        if not row:
            raise ValueError("Version row missing for job.")
        return dict(row)
    finally:
        _return_connection(conn)


def run_job(job: dict[str, Any], *, on_progress: ProgressFn | None = None) -> dict[str, Any]:
    """Process one claimed job: reuse index by hash, or ingest the stored PDF."""
    ctx = _load_job_context(job)
    job_pk = str(job["id"])
    document_id = str(ctx["catalog_document_id"])
    version_id = str(ctx["id"])
    filename = ctx["display_filename"]
    content_hash = ctx["content_hash"]

    def report(message: str, fraction: float) -> None:
        update_job(job_pk, progress_fraction=fraction, progress_message=message, status="processing")
        if on_progress:
            on_progress(message, fraction)

    try:
        current = get_catalog_document(document_id)
        if not current or current.get("lifecycle_status") == LIFECYCLE_DELETING:
            update_job(job_pk, status="cancelled", progress_message="Document is being deleted")
            return {"cancelled": True}
        set_document_lifecycle(document_id, LIFECYCLE_PROCESSING)
        report("Starting…", 0.02)

        reused = find_ready_document(content_hash)
        if not reused:
            catalog_hit = find_ready_vector_for_hash(content_hash)
            if catalog_hit and catalog_hit.get("vector_document_id"):
                reused = {
                    "document_id": str(catalog_hit["vector_document_id"]),
                    "page_count": catalog_hit.get("page_count") or 0,
                    "chunk_count": catalog_hit.get("chunk_count") or 0,
                }

        if reused:
            report("Reusing stored index for identical file content.", 0.9)
            update_version_index(
                version_id,
                vector_document_id=str(reused["document_id"]),
                page_count=int(reused.get("page_count") or 0),
                chunk_count=int(reused.get("chunk_count") or 0),
                embedding_model=OPENAI_EMBEDDING_MODEL,
                embedding_dims=OPENAI_EMBEDDING_DIMENSIONS,
            )
            set_document_lifecycle(document_id, LIFECYCLE_PROCESSED)
            update_job(job_pk, status="processed", progress_fraction=1.0, progress_message="Reused stored index")
            return {"reused": True, "vector_document_id": str(reused["document_id"])}

        pdf_bytes = get_blob_bytes(str(ctx["blob_id"]))
        if not pdf_bytes:
            raise ValueError("Original PDF bytes are missing from storage.")
        from uuid import uuid4 as _uuid4

        from utils.ai_usage import parse_openai_usage, record_usage
        from utils.llm_prompts import OPENAI_EMBEDDING_MODEL as _EMBED_MODEL

        def _record_ingest(usage_obj) -> None:
            tokens = parse_openai_usage(usage_obj)
            if not tokens:
                return
            try:
                record_usage(
                    category="ingestion",
                    provider="openai",
                    model=_EMBED_MODEL,
                    tokens=tokens,
                    call_id=str(_uuid4()),
                    processing_job_id=job_pk,
                    catalog_document_id=document_id,
                    document_version_id=version_id,
                    is_embedding=True,
                )
            except Exception:
                return

        client = get_cached_openai_client()
        result = ingest_pdf(
            client,
            pdf_bytes,
            filename,
            uploaded_by=None,
            on_progress=lambda message, fraction: report(message, 0.05 + 0.9 * fraction),
            on_embed_usage=_record_ingest,
        )
        live = get_catalog_document(document_id)
        if not live or live.get("lifecycle_status") == LIFECYCLE_DELETING:
            update_job(
                job_pk,
                status="cancelled",
                progress_message="Stopped because the document is being deleted",
            )
            return {"cancelled": True}
        update_version_index(
            version_id,
            vector_document_id=str(result["document_id"]),
            page_count=int(result.get("page_count") or 0),
            chunk_count=int(result.get("chunk_count") or 0),
            embedding_model=OPENAI_EMBEDDING_MODEL,
            embedding_dims=OPENAI_EMBEDDING_DIMENSIONS,
        )
        set_document_lifecycle(document_id, LIFECYCLE_PROCESSED)
        update_job(job_pk, status="processed", progress_fraction=1.0, progress_message="Indexed")
        return {"reused": bool(result.get("reused")), "vector_document_id": str(result["document_id"])}
    except Exception as exc:
        current = get_catalog_document(document_id)
        if current and current.get("lifecycle_status") != LIFECYCLE_DELETING:
            set_document_lifecycle(document_id, LIFECYCLE_FAILED)
        update_job(
            job_pk,
            status="failed",
            progress_message="Failed",
            error_text=str(exc),
        )
        raise


def _mark_version_jobs_processed(version_id: str, message: str) -> None:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE "{t['document_processing']}"
                    SET status = 'processed',
                        progress_fraction = 1,
                        progress_message = %s,
                        finished_at = now(),
                        heartbeat_at = now()
                    WHERE version_id = %s AND status IN ('pending', 'processing')""",
                (message, version_id),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def attach_ready_index_for_document(
    actor: dict[str, Any],
    document_id: str,
    *,
    vector_document_id: str | None = None,
) -> dict[str, Any]:
    """Point a catalog document at an already-ready vector index. Does not re-embed."""
    require_admin()
    doc = get_catalog_document(document_id)
    if not doc:
        raise ValueError("Document not found.")
    if not can_manage_project(str(doc["project_id"]), str(doc["department_id"]), actor):
        raise AuthorizationError("You cannot update this document.")
    version_id = str(doc.get("current_version_id") or "")
    if not version_id:
        raise ValueError("This document has no file version to attach.")
    if not doc.get("blob_id"):
        raise ValueError("Original PDF bytes are missing. Upload the PDF once so the viewer can load it.")

    reused = None
    content_hash = doc.get("content_hash")
    if content_hash:
        reused = find_ready_document(str(content_hash))
    if reused is None and vector_document_id:
        from utils.vector_store import list_ready_documents

        match = next(
            (row for row in list_ready_documents(100) if str(row["document_id"]) == str(vector_document_id)),
            None,
        )
        if not match:
            raise ValueError("That vector index is not ready.")
        reused = match
    if reused is None:
        raise ValueError(
            "No ready index matches this file hash. The bytes you uploaded may differ from the "
            "production file, or the production row is not status=ready. You can still pick a "
            "ready index from the list below."
        )

    update_version_index(
        version_id,
        vector_document_id=str(reused["document_id"]),
        page_count=int(reused.get("page_count") or 0),
        chunk_count=int(reused.get("chunk_count") or 0),
        embedding_model=OPENAI_EMBEDDING_MODEL,
        embedding_dims=OPENAI_EMBEDDING_DIMENSIONS,
    )
    set_document_lifecycle(document_id, LIFECYCLE_PROCESSED)
    _mark_version_jobs_processed(version_id, "Attached existing index")
    write_audit(
        action="document.attach_index",
        result="success",
        actor=actor,
        resource_type="document",
        resource_id=document_id,
        metadata={"vector_document_id": str(reused["document_id"]), "reused": True},
    )
    return reused


def drain_jobs(
    max_jobs: int = 3,
    *,
    on_progress: ProgressFn | None = None,
    include_processing: bool = False,
) -> list[dict[str, Any]]:
    """Claim and run up to max_jobs. Safe to call from an admin page rerun."""
    done: list[dict[str, Any]] = []
    for _ in range(max_jobs):
        job = claim_next_job(include_processing=include_processing)
        if not job:
            break
        try:
            outcome = run_job(job, on_progress=on_progress)
            done.append({"job_id": job.get("job_id"), "ok": True, **outcome})
        except Exception as exc:
            done.append({"job_id": job.get("job_id"), "ok": False, "error": str(exc)[:300]})
    return done
