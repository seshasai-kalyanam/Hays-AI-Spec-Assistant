"""AI usage ledger and cost calculation. Past rows keep the rate snapshot used at write time."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from psycopg2.extras import RealDictCursor

from utils.db_schema import ensure_app_schema, tables
from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

MILLION = Decimal("1000000")
DISPLAY_QUANTUM = Decimal("0.0001")


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the Neon database.")
    return conn


def parse_openai_usage(usage_obj: Any) -> dict[str, int]:
    """Normalize Responses API or embeddings usage into token counts."""
    if usage_obj is None:
        return {}
    if isinstance(usage_obj, dict):
        data = usage_obj
    else:
        data = {
            "input_tokens": getattr(usage_obj, "input_tokens", None),
            "output_tokens": getattr(usage_obj, "output_tokens", None),
            "prompt_tokens": getattr(usage_obj, "prompt_tokens", None),
            "completion_tokens": getattr(usage_obj, "completion_tokens", None),
            "total_tokens": getattr(usage_obj, "total_tokens", None),
        }
        details_in = getattr(usage_obj, "input_tokens_details", None)
        details_out = getattr(usage_obj, "output_tokens_details", None)
        if details_in is not None:
            data["cached_tokens"] = getattr(details_in, "cached_tokens", None)
        if details_out is not None:
            data["reasoning_tokens"] = getattr(details_out, "reasoning_tokens", None)
        nested = getattr(usage_obj, "input_tokens_details", None) or {}
        if not isinstance(nested, dict):
            nested = getattr(nested, "__dict__", {}) or {}
        if "cached_tokens" in (nested or {}):
            data["cached_tokens"] = nested.get("cached_tokens")
    input_tokens = int(data.get("input_tokens") or data.get("prompt_tokens") or 0)
    output_tokens = int(data.get("output_tokens") or data.get("completion_tokens") or 0)
    cached = int(data.get("cached_tokens") or data.get("cached_input_tokens") or 0)
    reasoning = int(data.get("reasoning_tokens") or 0)
    # Reasoning tokens are typically included in output_tokens; do not add them again.
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached,
        "reasoning_tokens": reasoning,
    }


def active_price(provider: str, model: str) -> dict[str, Any] | None:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{t['model_pricing']}"
                    WHERE provider = %s AND model = %s
                      AND effective_from <= now()
                      AND (effective_to IS NULL OR effective_to > now())
                    ORDER BY effective_from DESC LIMIT 1""",
                (provider, model),
            )
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        _return_connection(conn)


def compute_cost_usd(
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    input_rate: Decimal | None = None,
    output_rate: Decimal | None = None,
    cached_rate: Decimal | None = None,
    embedding_rate: Decimal | None = None,
    is_embedding: bool = False,
) -> tuple[Decimal | None, str]:
    """Return (cost, status). Cached tokens are billed at cached_rate, remainder at input_rate.

    Reasoning tokens are not billed separately when they are already inside output_tokens.
    """
    def _dec(value: Any) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(value))

    input_rate = _dec(input_rate)
    output_rate = _dec(output_rate)
    cached_rate = _dec(cached_rate)
    embedding_rate = _dec(embedding_rate)

    billable_input = max(input_tokens - cached_input_tokens, 0)
    if is_embedding:
        if embedding_rate is None and input_rate is None:
            return None, "unavailable"
        rate = embedding_rate if embedding_rate is not None else input_rate
        cost = (Decimal(input_tokens) / MILLION) * rate
        return cost, "complete"

    missing = []
    cost = Decimal("0")
    if input_tokens or cached_input_tokens:
        if billable_input and input_rate is None:
            missing.append("input")
        elif billable_input:
            cost += (Decimal(billable_input) / MILLION) * input_rate
        if cached_input_tokens:
            rate = cached_rate if cached_rate is not None else input_rate
            if rate is None:
                missing.append("cached_input")
            else:
                cost += (Decimal(cached_input_tokens) / MILLION) * rate
    if output_tokens:
        if output_rate is None:
            missing.append("output")
        else:
            cost += (Decimal(output_tokens) / MILLION) * output_rate
    if missing:
        return (cost if cost else None), "partial" if cost else "unavailable"
    if input_tokens == 0 and output_tokens == 0 and cached_input_tokens == 0:
        return None, "unavailable"
    return cost, "complete"


def format_cost_caption(cost_usd: Decimal | None, status: str) -> str:
    if status == "unavailable" or cost_usd is None:
        return "Estimated AI response cost: unavailable"
    quantized = cost_usd.quantize(DISPLAY_QUANTUM, rounding=ROUND_HALF_UP)
    label = "Estimated AI response cost"
    if status == "partial":
        return f"{label} (partial): ${quantized}"
    return f"{label}: ${quantized}"


def record_usage(
    *,
    category: str,
    provider: str,
    model: str,
    tokens: dict[str, int],
    call_id: str | None = None,
    response_id: str | None = None,
    processing_job_id: str | None = None,
    chat_thread_id: str | None = None,
    app_user_id: str | None = None,
    catalog_document_id: str | None = None,
    document_version_id: str | None = None,
    call_status: str = "success",
    is_embedding: bool = False,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    price = active_price(provider, model)
    input_rate = (price or {}).get("input_per_million")
    output_rate = (price or {}).get("output_per_million")
    cached_rate = (price or {}).get("cached_input_per_million")
    embedding_rate = (price or {}).get("embedding_per_million")
    cost, cost_status = compute_cost_usd(
        input_tokens=tokens.get("input_tokens", 0),
        output_tokens=tokens.get("output_tokens", 0),
        cached_input_tokens=tokens.get("cached_input_tokens", 0),
        input_rate=input_rate,
        output_rate=output_rate,
        cached_rate=cached_rate,
        embedding_rate=embedding_rate,
        is_embedding=is_embedding,
    )
    ensure_app_schema()
    t = tables()
    conn = _connect()
    row_id = call_id or str(uuid4())
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['ai_usage']}" (
                        call_id, response_id, processing_job_id, chat_thread_id, app_user_id,
                        catalog_document_id, document_version_id, category, provider, model,
                        input_tokens, output_tokens, cached_input_tokens, reasoning_tokens,
                        pricing_id, input_rate_per_million, output_rate_per_million,
                        cached_input_rate_per_million, embedding_rate_per_million,
                        cost_usd, cost_status, call_status, reasoning_effort
                    ) VALUES (
                        %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                    )
                    ON CONFLICT (call_id) DO NOTHING
                    RETURNING *""",
                (
                    row_id,
                    response_id,
                    processing_job_id,
                    chat_thread_id,
                    app_user_id,
                    catalog_document_id,
                    document_version_id,
                    category,
                    provider,
                    model,
                    tokens.get("input_tokens", 0),
                    tokens.get("output_tokens", 0),
                    tokens.get("cached_input_tokens", 0),
                    tokens.get("reasoning_tokens", 0),
                    (price or {}).get("id"),
                    input_rate,
                    output_rate,
                    cached_rate,
                    embedding_rate,
                    cost,
                    cost_status,
                    call_status,
                    reasoning_effort,
                ),
            )
            row = cur.fetchone()
        conn.commit()
        if row:
            return dict(row)
        existing = _usage_by_call_id(row_id)
        return existing or {"call_id": row_id, "cost_usd": cost, "cost_status": cost_status}
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _usage_by_call_id(call_id: str) -> dict[str, Any] | None:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(f"""SELECT * FROM "{t['ai_usage']}" WHERE call_id = %s""", (call_id,))
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        _return_connection(conn)


def summarize_response(response_id: str) -> dict[str, Any]:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT
                        coalesce(sum(input_tokens),0) AS input_tokens,
                        coalesce(sum(output_tokens),0) AS output_tokens,
                        coalesce(sum(cached_input_tokens),0) AS cached_input_tokens,
                        coalesce(sum(cost_usd),0) AS cost_usd,
                        bool_or(cost_status = 'unavailable') AS any_unavailable,
                        bool_or(cost_status = 'partial') AS any_partial,
                        count(*) AS calls
                    FROM "{t['ai_usage']}"
                    WHERE response_id = %s""",
                (response_id,),
            )
            row = dict(cur.fetchone() or {})
    finally:
        _return_connection(conn)
    if row.get("any_unavailable") and not row.get("cost_usd"):
        status = "unavailable"
        cost = None
    elif row.get("any_unavailable") or row.get("any_partial"):
        status = "partial"
        cost = Decimal(str(row.get("cost_usd") or 0))
    else:
        status = "complete"
        cost = Decimal(str(row.get("cost_usd") or 0))
    return {
        "input_tokens": int(row.get("input_tokens") or 0),
        "output_tokens": int(row.get("output_tokens") or 0),
        "cached_input_tokens": int(row.get("cached_input_tokens") or 0),
        "cost_usd": cost,
        "cost_status": status,
        "caption": format_cost_caption(cost, status),
        "calls": int(row.get("calls") or 0),
    }


def upsert_model_price(
    *,
    provider: str,
    model: str,
    input_per_million: Decimal | None,
    output_per_million: Decimal | None,
    cached_input_per_million: Decimal | None,
    embedding_per_million: Decimal | None,
    source_note: str = "",
) -> None:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE "{t['model_pricing']}"
                    SET effective_to = now()
                    WHERE provider = %s AND model = %s AND effective_to IS NULL""",
                (provider, model),
            )
            cur.execute(
                f"""INSERT INTO "{t['model_pricing']}"
                    (provider, model, input_per_million, output_per_million,
                     cached_input_per_million, embedding_per_million, source_note)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (
                    provider,
                    model,
                    input_per_million,
                    output_per_million,
                    cached_input_per_million,
                    embedding_per_million,
                    source_note or None,
                ),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def list_prices() -> list[dict[str, Any]]:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{t['model_pricing']}"
                    WHERE effective_to IS NULL
                    ORDER BY provider, model"""
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)
