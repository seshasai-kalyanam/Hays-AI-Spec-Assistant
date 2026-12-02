"""Scoped AI usage and catalog analytics for administrators."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from psycopg2.extras import RealDictCursor

from utils.db_schema import ensure_app_schema, tables
from utils.neon_utils import _return_connection, get_chat_threads_table_name, get_neon_connection


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the Neon database.")
    return conn


def _date_clause(column: str, start: datetime | None, end: datetime | None) -> tuple[str, list[Any]]:
    parts: list[str] = []
    params: list[Any] = []
    if start:
        parts.append(f"{column} >= %s")
        params.append(start)
    if end:
        parts.append(f"{column} < %s")
        params.append(end)
    sql = (" AND " + " AND ".join(parts)) if parts else ""
    return sql, params


def usage_summary(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    catalog_document_id: str | None = None,
) -> dict[str, Any]:
    ensure_app_schema()
    t = tables()
    extra, params = _date_clause("created_at", start, end)
    doc_sql = ""
    if catalog_document_id:
        doc_sql = " AND catalog_document_id = %s"
        params.append(catalog_document_id)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT
                        count(*) FILTER (WHERE category = 'chat') AS chat_calls,
                        count(*) FILTER (WHERE category = 'ingestion') AS ingestion_calls,
                        coalesce(sum(cost_usd) FILTER (WHERE category = 'chat'), 0) AS chat_cost,
                        coalesce(sum(cost_usd) FILTER (WHERE category = 'ingestion'), 0) AS ingestion_cost,
                        coalesce(sum(cost_usd), 0) AS total_cost,
                        coalesce(sum(input_tokens), 0) AS input_tokens,
                        coalesce(sum(output_tokens), 0) AS output_tokens,
                        count(DISTINCT app_user_id) AS users,
                        count(DISTINCT response_id) FILTER (WHERE response_id IS NOT NULL) AS responses
                    FROM "{t['ai_usage']}"
                    WHERE 1=1 {extra} {doc_sql}""",
                tuple(params),
            )
            return dict(cur.fetchone() or {})
    finally:
        _return_connection(conn)


def usage_by_day(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    extra, params = _date_clause("created_at", start, end)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT date_trunc('day', created_at) AS day,
                           coalesce(sum(cost_usd),0) AS cost_usd,
                           count(*) AS calls
                    FROM "{t['ai_usage']}"
                    WHERE 1=1 {extra}
                    GROUP BY 1 ORDER BY 1""",
                tuple(params),
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def catalog_counts() -> dict[str, Any]:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT
                    (SELECT count(*) FROM "{t['users']}") AS users,
                    (SELECT count(*) FROM "{t['departments']}" WHERE status = 'active') AS departments,
                    (SELECT count(*) FROM "{t['projects']}" WHERE status = 'active') AS projects,
                    (SELECT count(*) FROM "{t['catalog_documents']}"
                        WHERE publication_status = 'published' AND lifecycle_status = 'processed') AS published_documents
                """
            )
            row = dict(cur.fetchone() or {})
            cur.execute(
                f"""SELECT count(*) AS sessions FROM "{get_chat_threads_table_name()}"
                    WHERE archived_at IS NULL"""
            )
            row["sessions"] = int((cur.fetchone() or {}).get("sessions") or 0)
            return row
    finally:
        _return_connection(conn)


def usage_rows_for_export(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    extra, params = _date_clause("u.created_at", start, end)
    params.append(limit)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT u.created_at, u.category, u.model, u.input_tokens, u.output_tokens,
                           u.cached_input_tokens, u.cost_usd, u.cost_status, u.call_status,
                           usr.email
                    FROM "{t['ai_usage']}" u
                    LEFT JOIN "{t['users']}" usr ON usr.id = u.app_user_id
                    WHERE 1=1 {extra}
                    ORDER BY u.created_at DESC
                    LIMIT %s""",
                tuple(params),
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
