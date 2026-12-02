"""Administrative audit log. Never store secrets, tokens, or full chat contents."""

from __future__ import annotations

from typing import Any

from psycopg2.extras import Json, RealDictCursor

from utils.db_schema import ensure_app_schema, tables
from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection


def write_audit(
    *,
    action: str,
    result: str,
    actor: dict[str, Any] | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    scope: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Best-effort insert. Failures are swallowed so the calling UI still works."""
    try:
        ensure_app_schema()
        t = tables()
        conn = get_neon_connection()
        if conn is None:
            return
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""INSERT INTO "{t['audit_logs']}"
                        (actor_user_id, actor_email, action, resource_type, resource_id,
                         scope, result, metadata)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        (actor or {}).get("id"),
                        (actor or {}).get("email"),
                        action,
                        resource_type,
                        None if resource_id is None else str(resource_id),
                        scope,
                        result,
                        Json(metadata or {}),
                    ),
                )
            conn.commit()
        except Exception:
            _safe_rollback(conn)
        finally:
            _return_connection(conn)
    except Exception:
        return


def list_audit_logs(
    *,
    limit: int = 200,
    action: str | None = None,
) -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    conn = get_neon_connection()
    if conn is None:
        return []
    try:
        sql = f"""SELECT * FROM "{t['audit_logs']}" """
        params: list[Any] = []
        if action:
            sql += " WHERE action = %s"
            params.append(action)
        sql += " ORDER BY created_at DESC LIMIT %s"
        params.append(limit)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)
