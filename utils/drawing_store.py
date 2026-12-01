"""Neon storage for Review Drawing: documents, sheets, rooms, and room-tagged fixtures."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import streamlit as st
from psycopg2.extras import execute_values

from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

DEFAULT_DRAWING_TABLE_PREFIX = "hays_drawing"
ANALYSIS_VERSION = 5

_schema_ready = False


class DrawingStoreUnavailable(RuntimeError):
    """Raised when the Neon database cannot be reached for drawing storage."""


def _table_prefix() -> str:
    try:
        cfg = st.secrets.get("neon_db") or {}
        prefix = cfg.get("DRAWING_TABLE_PREFIX") or DEFAULT_DRAWING_TABLE_PREFIX
    except Exception:
        prefix = DEFAULT_DRAWING_TABLE_PREFIX
    return re.sub(r"[^a-z0-9_]", "_", str(prefix).lower())


def _tables() -> dict[str, str]:
    prefix = _table_prefix()
    return {
        "documents": f"{prefix}_documents",
        "sheets": f"{prefix}_sheets",
        "rooms": f"{prefix}_rooms",
        "fixtures": f"{prefix}_fixtures",
        "regions": f"{prefix}_regions",
        "devices": f"{prefix}_devices",
        "classes": f"{prefix}_symbol_classes",
        "usage": f"{prefix}_usage",
    }


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise DrawingStoreUnavailable(
            "Could not connect to the Neon database. Check [neon_db] in .streamlit/secrets.toml."
        )
    return conn


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_drawing_schema() -> None:
    """Create the drawing tables once per process (idempotent)."""
    global _schema_ready
    if _schema_ready:
        return
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS "{t['documents']}" (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    file_hash TEXT NOT NULL UNIQUE,
                    file_name TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'processing',
                    uploaded_by TEXT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );

                ALTER TABLE "{t['documents']}"
                    ADD COLUMN IF NOT EXISTS analysis_version INTEGER NOT NULL DEFAULT 1;

                CREATE TABLE IF NOT EXISTS "{t['sheets']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL,
                    sheet_number TEXT NOT NULL DEFAULT '',
                    sheet_type TEXT NOT NULL DEFAULT 'other',
                    width_pt REAL NULL,
                    height_pt REAL NULL,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (document_id, page_number)
                );

                CREATE TABLE IF NOT EXISTS "{t['rooms']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL,
                    room_number TEXT NOT NULL,
                    room_name TEXT NOT NULL DEFAULT '',
                    x REAL NULL,
                    y REAL NULL
                );
                CREATE INDEX IF NOT EXISTS "{t['rooms']}_doc_idx"
                    ON "{t['rooms']}" (document_id, room_number);

                CREATE TABLE IF NOT EXISTS "{t['fixtures']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL,
                    fixture_type TEXT NOT NULL,
                    room_number TEXT NOT NULL,
                    circuit_suffix TEXT NOT NULL DEFAULT '',
                    x0 REAL NULL, y0 REAL NULL, x1 REAL NULL, y1 REAL NULL
                );
                CREATE INDEX IF NOT EXISTS "{t['fixtures']}_doc_room_idx"
                    ON "{t['fixtures']}" (document_id, room_number, fixture_type);

                CREATE TABLE IF NOT EXISTS "{t['regions']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL,
                    room_number TEXT NOT NULL,
                    method TEXT NOT NULL DEFAULT '',
                    x0 REAL NOT NULL, y0 REAL NOT NULL, x1 REAL NOT NULL, y1 REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS "{t['regions']}_doc_idx"
                    ON "{t['regions']}" (document_id, room_number);

                CREATE TABLE IF NOT EXISTS "{t['devices']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    page_number INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    signature TEXT NOT NULL DEFAULT '',
                    tag TEXT NOT NULL DEFAULT '',
                    group_name TEXT NULL,
                    category TEXT NULL,
                    is_device BOOLEAN NULL,
                    room_number TEXT NOT NULL,
                    x0 REAL NOT NULL, y0 REAL NOT NULL, x1 REAL NOT NULL, y1 REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS "{t['devices']}_doc_room_idx"
                    ON "{t['devices']}" (document_id, room_number, category);
                CREATE INDEX IF NOT EXISTS "{t['devices']}_doc_sig_idx"
                    ON "{t['devices']}" (document_id, signature);

                CREATE TABLE IF NOT EXISTS "{t['classes']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NOT NULL REFERENCES "{t['documents']}"(id) ON DELETE CASCADE,
                    signature TEXT NOT NULL,
                    is_device BOOLEAN NOT NULL,
                    group_name TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '',
                    example_tag TEXT NOT NULL DEFAULT '',
                    instances INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (document_id, signature)
                );

                CREATE TABLE IF NOT EXISTS "{t['usage']}" (
                    id BIGSERIAL PRIMARY KEY,
                    document_id UUID NULL,
                    purpose TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE INDEX IF NOT EXISTS "{t['usage']}_doc_idx"
                    ON "{t['usage']}" (document_id);
            """)
        conn.commit()
        _schema_ready = True
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def find_ready_document(pdf_hash: str) -> dict[str, Any] | None:
    """Return the stored, fully extracted document for this file hash, if any."""
    ensure_drawing_schema()
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id, file_name, page_count FROM "{t['documents']}"
                    WHERE file_hash = %s AND status = 'ready' AND analysis_version = %s""",
                (pdf_hash, ANALYSIS_VERSION),
            )
            row = cur.fetchone()
        if not row:
            return None
        return {"document_id": str(row[0]), "file_name": row[1], "page_count": row[2]}
    finally:
        _return_connection(conn)


def save_extraction(
    pdf_hash: str,
    file_name: str,
    uploaded_by: str | None,
    extraction: dict[str, Any],
    analysis: dict[str, list[dict[str, Any]]] | None = None,
) -> str:
    """Store one extraction (plus plan analysis) and return its document id. Replaces an earlier attempt."""
    ensure_drawing_schema()
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f'DELETE FROM "{t["documents"]}" WHERE file_hash = %s', (pdf_hash,))
            cur.execute(
                f"""INSERT INTO "{t['documents']}" (file_hash, file_name, page_count, uploaded_by)
                    VALUES (%s, %s, %s, %s) RETURNING id""",
                (pdf_hash, file_name, extraction["page_count"], uploaded_by),
            )
            document_id = cur.fetchone()[0]
            _insert_rows(
                cur, t["sheets"], document_id, extraction["sheets"],
                ("page_number", "sheet_number", "sheet_type", "width_pt", "height_pt", "word_count"),
            )
            _insert_rows(
                cur, t["rooms"], document_id, extraction["rooms"],
                ("page_number", "room_number", "room_name", "x", "y"),
            )
            _insert_rows(
                cur, t["fixtures"], document_id, extraction["fixtures"],
                ("page_number", "fixture_type", "room_number", "circuit_suffix", "x0", "y0", "x1", "y1"),
            )
            _insert_rows(
                cur, t["devices"], document_id, _device_rows(extraction, analysis or {}),
                ("page_number", "source", "signature", "tag", "group_name", "category", "is_device",
                 "room_number", "x0", "y0", "x1", "y1"),
            )
            _insert_rows(
                cur, t["regions"], document_id, _region_rows(analysis or {}),
                ("page_number", "room_number", "method", "x0", "y0", "x1", "y1"),
            )
            cur.execute(
                f"""UPDATE "{t['documents']}"
                    SET status = 'ready', analysis_version = %s, updated_at = now()
                    WHERE id = %s""",
                (ANALYSIS_VERSION, document_id),
            )
        conn.commit()
        return str(document_id)
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _insert_rows(cur, table: str, document_id, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> None:
    if not rows:
        return
    column_sql = ", ".join(("document_id",) + columns)
    execute_values(
        cur,
        f'INSERT INTO "{table}" ({column_sql}) VALUES %s',
        [(document_id,) + tuple(row[c] for c in columns) for row in rows],
    )


def _fetch_dicts(sql: str, params: tuple) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d[0] for d in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]
    finally:
        _return_connection(conn)


def load_sheets(document_id: str) -> list[dict[str, Any]]:
    t = _tables()
    return _fetch_dicts(
        f"""SELECT page_number, sheet_number, sheet_type, word_count
            FROM "{t['sheets']}" WHERE document_id = %s ORDER BY page_number""",
        (document_id,),
    )


def load_rooms(document_id: str) -> list[dict[str, Any]]:
    """One row per room number, with its name and the pages it appears on."""
    t = _tables()
    return _fetch_dicts(
        f"""SELECT room_number,
                   max(NULLIF(room_name, '')) AS room_name,
                   string_agg(DISTINCT page_number::text, ', ') AS pages
            FROM "{t['rooms']}" WHERE document_id = %s
            GROUP BY room_number ORDER BY room_number""",
        (document_id,),
    )


def load_fixture_counts(document_id: str) -> list[dict[str, Any]]:
    """Fixture counts per room and type, with each room's name."""
    t = _tables()
    return _fetch_dicts(
        f"""SELECT f.room_number,
                   (SELECT max(NULLIF(r.room_name, '')) FROM "{t['rooms']}" r
                     WHERE r.document_id = f.document_id AND r.room_number = f.room_number) AS room_name,
                   f.fixture_type,
                   count(*)::int AS fixture_count
            FROM "{t['fixtures']}" f WHERE f.document_id = %s
            GROUP BY f.document_id, f.room_number, f.fixture_type
            ORDER BY f.room_number, f.fixture_type""",
        (document_id,),
    )


LIGHTING_GROUP = "Lighting"


def _rect_columns(rect: Any) -> dict[str, float]:
    return {"x0": float(rect[0]), "y0": float(rect[1]), "x1": float(rect[2]), "y1": float(rect[3])}


def _device_rows(extraction: dict[str, Any], analysis: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Room-tagged lighting fixtures (known) plus candidate symbols (classified later)."""
    rows = [
        {
            "page_number": f["page_number"], "source": "tag", "signature": "", "tag": f["fixture_type"],
            "group_name": LIGHTING_GROUP, "category": f["fixture_type"], "is_device": True,
            "room_number": f["room_number"], **_rect_columns((f["x0"], f["y0"], f["x1"], f["y1"])),
        }
        for f in extraction["fixtures"]
    ]
    rows.extend(
        {
            "page_number": c["page_number"], "source": "symbol", "signature": c["signature"], "tag": c["tag"],
            "group_name": None, "category": None, "is_device": None,
            "room_number": c["room_number"], **_rect_columns(c["rect"]),
        }
        for c in analysis.get("candidates", [])
    )
    return rows


def _region_rows(analysis: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return [
        {"page_number": r["page_number"], "room_number": r["room_number"], "method": r["method"],
         **_rect_columns(r["rect"])}
        for r in analysis.get("regions", [])
    ]


def pending_symbol_exemplars(document_id: str) -> list[dict[str, Any]]:
    """One example per not-yet-classified symbol shape, with how many times it occurs."""
    t = _tables()
    return _fetch_dicts(
        f"""SELECT DISTINCT ON (signature) signature, page_number, tag, x0, y0, x1, y1,
                   count(*) OVER (PARTITION BY signature)::int AS instances
            FROM "{t['devices']}"
            WHERE document_id = %s AND source = 'symbol' AND is_device IS NULL
            ORDER BY signature, (tag = ''), id""",
        (document_id,),
    )


def save_symbol_classes(document_id: str, classes: list[dict[str, Any]]) -> None:
    """Store the model's verdict per symbol shape and apply it to every matching device row."""
    if not classes:
        return
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for c in classes:
                cur.execute(
                    f"""INSERT INTO "{t['classes']}"
                            (document_id, signature, is_device, group_name, category, example_tag, instances)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (document_id, signature) DO UPDATE SET
                            is_device = EXCLUDED.is_device, group_name = EXCLUDED.group_name,
                            category = EXCLUDED.category, example_tag = EXCLUDED.example_tag,
                            instances = EXCLUDED.instances""",
                    (document_id, c["signature"], c["is_device"], c["group_name"], c["category"],
                     c.get("tag", ""), c.get("instances", 0)),
                )
                cur.execute(
                    f"""UPDATE "{t['devices']}"
                        SET is_device = %s, group_name = %s, category = %s
                        WHERE document_id = %s AND source = 'symbol' AND signature = %s""",
                    (c["is_device"], c["group_name"] or None, c["category"] or None, document_id, c["signature"]),
                )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def reset_symbol_classes(document_id: str) -> None:
    """Forget every symbol verdict for a document so it is classified again."""
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f'DELETE FROM "{t["classes"]}" WHERE document_id = %s', (document_id,))
            cur.execute(
                f"""UPDATE "{t['devices']}" SET is_device = NULL, group_name = NULL, category = NULL
                    WHERE document_id = %s AND source = 'symbol'""",
                (document_id,),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def load_device_counts(document_id: str) -> list[dict[str, Any]]:
    """Confirmed devices counted per room, sheet page, group, and category."""
    t = _tables()
    return _fetch_dicts(
        f"""SELECT d.room_number,
                   (SELECT max(NULLIF(r.room_name, '')) FROM "{t['rooms']}" r
                     WHERE r.document_id = d.document_id AND r.room_number = d.room_number) AS room_name,
                   d.page_number, d.group_name, d.category, count(*)::int AS device_count
            FROM "{t['devices']}" d
            WHERE d.document_id = %s AND d.is_device IS TRUE AND d.category IS NOT NULL
            GROUP BY d.document_id, d.room_number, d.page_number, d.group_name, d.category
            ORDER BY d.room_number, d.page_number, d.group_name, d.category""",
        (document_id,),
    )


def load_device_rows(document_id: str) -> list[dict[str, Any]]:
    """Every confirmed device with its location, for evidence images."""
    t = _tables()
    return _fetch_dicts(
        f"""SELECT room_number, page_number, group_name, category, source, tag, x0, y0, x1, y1
            FROM "{t['devices']}"
            WHERE document_id = %s AND is_device IS TRUE AND category IS NOT NULL""",
        (document_id,),
    )


def load_regions(document_id: str) -> list[dict[str, Any]]:
    t = _tables()
    return _fetch_dicts(
        f"""SELECT room_number, page_number, method, x0, y0, x1, y1
            FROM "{t['regions']}" WHERE document_id = %s""",
        (document_id,),
    )


def count_unclassified(document_id: str) -> int:
    t = _tables()
    rows = _fetch_dicts(
        f"""SELECT count(*)::int AS n FROM "{t['devices']}"
            WHERE document_id = %s AND source = 'symbol' AND is_device IS NULL""",
        (document_id,),
    )
    return rows[0]["n"] if rows else 0


def save_usage(
    document_id: str | None, purpose: str, model: str,
    input_tokens: int, cached_tokens: int, output_tokens: int, cost_usd: float,
) -> None:
    ensure_drawing_schema()
    t = _tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""INSERT INTO "{t['usage']}"
                        (document_id, purpose, model, input_tokens, cached_tokens, output_tokens, cost_usd)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (document_id, purpose, model, input_tokens, cached_tokens, output_tokens, cost_usd),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def load_usage(document_ids: list[str]) -> list[dict[str, Any]]:
    """Token and dollar totals per purpose and model for the given documents."""
    if not document_ids:
        return []
    t = _tables()
    return _fetch_dicts(
        f"""SELECT purpose, model, count(*)::int AS calls,
                   sum(input_tokens)::int AS input_tokens, sum(cached_tokens)::int AS cached_tokens,
                   sum(output_tokens)::int AS output_tokens, sum(cost_usd) AS cost_usd
            FROM "{t['usage']}" WHERE document_id = ANY(%s::uuid[])
            GROUP BY purpose, model ORDER BY purpose, model""",
        (document_ids,),
    )
