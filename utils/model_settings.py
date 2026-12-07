"""Globally published chat/checklist model and reasoning effort.

All callers use the published row. When none exists, the default is Sol at low
effort. Draft choices stay in the Streamlit session until Publish.
"""

from __future__ import annotations

from typing import Any

from utils.llm_prompts import (
    OPENAI_DEFAULT_MODEL,
    OPENAI_FAST_MODEL,
    OPENAI_PRO_MODEL,
)

PROVIDER = "openai"
EFFORTS = ("low", "medium", "high")
# These three ids already go through Responses API reasoning.effort in openai_client.
# low/medium/high are the effort values that client already sends. No other ids.
MODEL_CARDS: tuple[dict[str, str], ...] = (
    {"label": "Terra", "model": OPENAI_FAST_MODEL},
    {"label": "Sol", "model": OPENAI_DEFAULT_MODEL},
    {"label": "Astra", "model": OPENAI_PRO_MODEL},
)
_ALLOWED_MODELS = {card["model"]: card["label"] for card in MODEL_CARDS}
_SUPPORTED_EFFORTS = {card["model"]: EFFORTS for card in MODEL_CARDS}


def model_label(model: str) -> str:
    return _ALLOWED_MODELS.get(model, model)


def supported_efforts(model: str) -> tuple[str, ...]:
    return _SUPPORTED_EFFORTS.get(model, ())


def default_chat_config() -> dict[str, Any]:
    """Sol / low when nothing has been published."""
    return {
        "model": OPENAI_DEFAULT_MODEL,
        "effort": "low",
        "version": 0,
        "provider": PROVIDER,
        "label": "Sol",
        "published_by": None,
        "published_at": None,
    }


def validate_selection(model: str, effort: str) -> tuple[str, str]:
    """Reject unknown model ids and efforts this client does not send."""
    chosen = (model or "").strip()
    level = (effort or "").strip().lower()
    if chosen not in _ALLOWED_MODELS:
        raise ValueError("That model is not one of Terra, Sol, or Astra.")
    allowed = supported_efforts(chosen)
    if level not in allowed:
        raise ValueError(
            f"{model_label(chosen)} does not support effort '{level}'. "
            f"Use {', '.join(allowed)}."
        )
    return chosen, level


def astra_is_published() -> bool:
    """True only after a Super Admin publishes Astra. Sol and Terra stay user-selected."""
    cfg = published_chat_config()
    return int(cfg.get("version") or 0) > 0 and cfg.get("model") == OPENAI_PRO_MODEL


def resolve_chat_model(selected: str | None) -> str:
    """Astra when a Super Admin published it. Otherwise Sol or Terra, defaulting to Sol."""
    if astra_is_published():
        return OPENAI_PRO_MODEL
    if selected in (OPENAI_DEFAULT_MODEL, OPENAI_FAST_MODEL):
        return str(selected)
    return OPENAI_DEFAULT_MODEL


def published_chat_config() -> dict[str, Any]:
    """Current published model and effort. Defaults to Sol without writing a row."""
    try:
        row = _read_current()
    except Exception:
        return default_chat_config()
    if not row:
        return default_chat_config()
    try:
        model, effort = validate_selection(str(row["model"]), str(row["effort"]))
    except ValueError:
        return default_chat_config()
    return {
        "model": model,
        "effort": effort,
        "version": int(row.get("version") or 0),
        "provider": row.get("provider") or PROVIDER,
        "label": model_label(model),
        "published_by": row.get("published_by"),
        "published_at": row.get("published_at"),
    }


def publish_chat_config(model: str, effort: str) -> dict[str, Any]:
    """Persist a new published version. Super Admin is checked on the server."""
    from utils.audit import write_audit
    from utils.identity import AuthorizationError, require_super_admin

    model, effort = validate_selection(model, effort)
    try:
        actor = require_super_admin()
    except AuthorizationError:
        write_audit(
            action="model.publish",
            result="denied",
            resource_type="model_config",
            metadata={"model": model, "effort": effort},
        )
        raise
    from psycopg2.extras import RealDictCursor

    from utils.db_schema import ensure_app_schema, tables
    from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

    ensure_app_schema()
    t = tables()
    table = t["model_publications"]
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the database to publish model settings.")
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT COALESCE(MAX(version), 0) AS version
                    FROM "{table}" """
            )
            current = cur.fetchone()
            version = int((current or {}).get("version") or 0) + 1
            cur.execute(f"""UPDATE "{table}" SET is_current = false WHERE is_current""")
            cur.execute(
                f"""INSERT INTO "{table}"
                    (version, provider, model, effort, published_by, is_current)
                    VALUES (%s, %s, %s, %s, %s, true)
                    RETURNING *""",
                (version, PROVIDER, model, effort, actor.get("id")),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)
    write_audit(
        action="model.publish",
        result="success",
        actor=actor,
        resource_type="model_config",
        resource_id=str(row.get("id")),
        metadata={"model": model, "effort": effort, "version": version},
    )
    return {
        "model": model,
        "effort": effort,
        "version": version,
        "provider": PROVIDER,
        "label": model_label(model),
        "published_by": row.get("published_by"),
        "published_at": row.get("published_at"),
    }


def _read_current() -> dict[str, Any] | None:
    from psycopg2.extras import RealDictCursor

    from utils.db_schema import ensure_app_schema, tables
    from utils.neon_utils import _return_connection, get_neon_connection

    ensure_app_schema()
    conn = get_neon_connection()
    if conn is None:
        return None
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{tables()['model_publications']}"
                    WHERE is_current
                    ORDER BY version DESC
                    LIMIT 1"""
            )
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        _return_connection(conn)
