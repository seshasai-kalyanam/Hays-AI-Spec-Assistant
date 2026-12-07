"""Versioned Neon schema for catalog, identity, usage, and audit tables.

Existing vector tables (`{prefix}_documents`, `{prefix}_chunks`) and chat-log
tables are left in place. New catalog documents use `{prefix}_catalog_documents`
so they never collide with the vector-store document index.
"""

from __future__ import annotations

import re
from typing import Any

import streamlit as st

from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

SCHEMA_VERSION = 1
DEFAULT_PREFIX = "hays_spec"
_schema_ready = False


def table_prefix() -> str:
    try:
        cfg = st.secrets.get("neon_db") or {}
        prefix = cfg.get("CATALOG_TABLE_PREFIX") or cfg.get("VECTOR_TABLE_PREFIX") or DEFAULT_PREFIX
    except Exception:
        prefix = DEFAULT_PREFIX
    return re.sub(r"[^a-z0-9_]", "_", str(prefix).lower())


def tables() -> dict[str, str]:
    p = table_prefix()
    return {
        "users": f"{p}_app_users",
        "admins": f"{p}_admins",
        "resource_permissions": f"{p}_resource_permissions",
        "departments": f"{p}_departments",
        "projects": f"{p}_projects",
        "catalog_documents": f"{p}_catalog_documents",
        "document_versions": f"{p}_document_versions",
        "document_blobs": f"{p}_document_blobs",
        "document_processing": f"{p}_document_processing",
        "ai_usage": f"{p}_ai_usage",
        "model_pricing": f"{p}_model_pricing",
        "audit_logs": f"{p}_audit_logs",
        "schema_meta": f"{p}_schema_meta",
        "vector_documents": f"{p}_documents",
        "vector_chunks": f"{p}_chunks",
        "model_publications": f"{p}_model_publications",
        "response_collections": f"{p}_response_collections",
        "deletion_jobs": f"{p}_deletion_jobs",
    }


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError(
            "Could not connect to the Neon database. Check [neon_db] in .streamlit/secrets.toml."
        )
    return conn


def _sql() -> str:
    t = tables()
    return f"""
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS "{t['schema_meta']}" (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS "{t['users']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    email TEXT NOT NULL,
    name TEXT NULL,
    nickname TEXT NULL,
    picture_url TEXT NULL,
    email_verified BOOLEAN NOT NULL DEFAULT false,
    status TEXT NOT NULL DEFAULT 'active',
    last_department_id UUID NULL,
    last_project_id UUID NULL,
    last_document_id UUID NULL,
    first_login_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (issuer, subject)
);

CREATE INDEX IF NOT EXISTS "{t['users']}_email_idx"
    ON "{t['users']}" (lower(email));

CREATE TABLE IF NOT EXISTS "{t['admins']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES "{t['users']}"(id),
    role TEXT NOT NULL,
    scope_type TEXT NOT NULL DEFAULT 'all',
    scope_id UUID NULL,
    active BOOLEAN NOT NULL DEFAULT true,
    granted_by UUID NULL REFERENCES "{t['users']}"(id),
    granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS "{t['admins']}_active_scope_idx"
    ON "{t['admins']}" (
        user_id, role, scope_type, COALESCE(scope_id, '00000000-0000-0000-0000-000000000000')
    )
    WHERE active AND revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS "{t['resource_permissions']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES "{t['users']}"(id) ON DELETE CASCADE,
    resource_type TEXT NOT NULL,
    resource_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, resource_type, resource_id)
);

CREATE TABLE IF NOT EXISTS "{t['departments']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    description TEXT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_by UUID NULL REFERENCES "{t['users']}"(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS "{t['departments']}_name_active_idx"
    ON "{t['departments']}" (lower(name))
    WHERE status <> 'archived';

CREATE TABLE IF NOT EXISTS "{t['projects']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id UUID NOT NULL REFERENCES "{t['departments']}"(id),
    name TEXT NOT NULL,
    project_number TEXT NULL,
    description TEXT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_by UUID NULL REFERENCES "{t['users']}"(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS "{t['projects']}_dept_name_active_idx"
    ON "{t['projects']}" (department_id, lower(name))
    WHERE status <> 'archived';

CREATE TABLE IF NOT EXISTS "{t['document_blobs']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content_hash TEXT NOT NULL UNIQUE,
    bytes BYTEA NOT NULL,
    byte_size BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS "{t['catalog_documents']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id UUID NOT NULL REFERENCES "{t['projects']}"(id),
    display_filename TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL DEFAULT 'uploaded',
    publication_status TEXT NOT NULL DEFAULT 'unpublished',
    current_version_id UUID NULL,
    created_by UUID NULL REFERENCES "{t['users']}"(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "{t['catalog_documents']}_project_idx"
    ON "{t['catalog_documents']}" (project_id);

CREATE TABLE IF NOT EXISTS "{t['document_versions']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES "{t['catalog_documents']}"(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    blob_id UUID NULL REFERENCES "{t['document_blobs']}"(id),
    vector_document_id UUID NULL,
    file_size_bytes BIGINT NULL,
    page_count INTEGER NULL,
    chunk_count INTEGER NULL,
    embedding_model TEXT NULL,
    embedding_dims INTEGER NULL,
    created_by UUID NULL REFERENCES "{t['users']}"(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_number)
);

CREATE INDEX IF NOT EXISTS "{t['document_versions']}_hash_idx"
    ON "{t['document_versions']}" (content_hash);

CREATE TABLE IF NOT EXISTS "{t['document_processing']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES "{t['document_versions']}"(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending',
    progress_fraction REAL NOT NULL DEFAULT 0,
    progress_message TEXT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    error_text TEXT NULL,
    actor_user_id UUID NULL REFERENCES "{t['users']}"(id),
    processing_cost_usd NUMERIC(18, 8) NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    heartbeat_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "{t['document_processing']}_status_idx"
    ON "{t['document_processing']}" (status, created_at);

CREATE TABLE IF NOT EXISTS "{t['model_pricing']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    input_per_million NUMERIC(18, 8) NULL,
    output_per_million NUMERIC(18, 8) NULL,
    cached_input_per_million NUMERIC(18, 8) NULL,
    embedding_per_million NUMERIC(18, 8) NULL,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ NULL,
    source_note TEXT NULL
);

CREATE INDEX IF NOT EXISTS "{t['model_pricing']}_model_idx"
    ON "{t['model_pricing']}" (provider, model, effective_from DESC);

CREATE TABLE IF NOT EXISTS "{t['ai_usage']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id TEXT NOT NULL UNIQUE,
    response_id TEXT NULL,
    processing_job_id UUID NULL REFERENCES "{t['document_processing']}"(id),
    chat_thread_id UUID NULL,
    app_user_id UUID NULL REFERENCES "{t['users']}"(id),
    catalog_document_id UUID NULL,
    document_version_id UUID NULL,
    category TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'openai',
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    pricing_id UUID NULL REFERENCES "{t['model_pricing']}"(id),
    input_rate_per_million NUMERIC(18, 8) NULL,
    output_rate_per_million NUMERIC(18, 8) NULL,
    cached_input_rate_per_million NUMERIC(18, 8) NULL,
    embedding_rate_per_million NUMERIC(18, 8) NULL,
    cost_usd NUMERIC(18, 8) NULL,
    cost_status TEXT NOT NULL DEFAULT 'unavailable',
    call_status TEXT NOT NULL DEFAULT 'success',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "{t['ai_usage']}_response_idx"
    ON "{t['ai_usage']}" (response_id);
CREATE INDEX IF NOT EXISTS "{t['ai_usage']}_user_idx"
    ON "{t['ai_usage']}" (app_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS "{t['ai_usage']}_doc_idx"
    ON "{t['ai_usage']}" (catalog_document_id, created_at DESC);

CREATE TABLE IF NOT EXISTS "{t['audit_logs']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_user_id UUID NULL,
    actor_email TEXT NULL,
    action TEXT NOT NULL,
    resource_type TEXT NULL,
    resource_id TEXT NULL,
    scope TEXT NULL,
    result TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "{t['audit_logs']}_actor_idx"
    ON "{t['audit_logs']}" (actor_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS "{t['audit_logs']}_action_idx"
    ON "{t['audit_logs']}" (action, created_at DESC);

CREATE TABLE IF NOT EXISTS "{t['model_publications']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version INTEGER NOT NULL,
    provider TEXT NOT NULL DEFAULT 'openai',
    model TEXT NOT NULL,
    effort TEXT NOT NULL,
    published_by UUID NULL,
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_current BOOLEAN NOT NULL DEFAULT true
);

CREATE UNIQUE INDEX IF NOT EXISTS "{t['model_publications']}_current_idx"
    ON "{t['model_publications']}" (is_current)
    WHERE is_current;

CREATE TABLE IF NOT EXISTS "{t['response_collections']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    app_user_id UUID NOT NULL REFERENCES "{t['users']}"(id),
    entry_id TEXT NOT NULL,
    question TEXT NULL,
    prompt TEXT NULL,
    answer TEXT NOT NULL,
    catalog_document_id UUID NULL,
    document_version_id UUID NULL,
    filename TEXT NULL,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_message_index INTEGER NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (app_user_id, entry_id)
);

CREATE INDEX IF NOT EXISTS "{t['response_collections']}_user_idx"
    ON "{t['response_collections']}" (app_user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS "{t['deletion_jobs']}" (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    target_type TEXT NOT NULL,
    target_id UUID NOT NULL,
    status TEXT NOT NULL,
    actor_user_id UUID NULL,
    summary JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    counts JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    error_text TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "{t['deletion_jobs']}_target_idx"
    ON "{t['deletion_jobs']}" (target_type, target_id, created_at DESC);

INSERT INTO "{t['schema_meta']}" (version)
VALUES ({SCHEMA_VERSION})
ON CONFLICT (version) DO NOTHING;
"""


def _alter_chat_threads_sql(chat_table: str) -> str:
    return f"""
ALTER TABLE "{chat_table}" ADD COLUMN IF NOT EXISTS app_user_id UUID NULL;
ALTER TABLE "{chat_table}" ADD COLUMN IF NOT EXISTS catalog_document_id UUID NULL;
ALTER TABLE "{chat_table}" ADD COLUMN IF NOT EXISTS document_version_id UUID NULL;
CREATE INDEX IF NOT EXISTS "{chat_table}_user_doc_idx"
    ON "{chat_table}" (user_email, catalog_document_id, updated_at DESC)
    WHERE archived_at IS NULL;
"""


def _seed_embedding_price_sql() -> str:
    """Public OpenAI list price for text-embedding-3-large (USD / 1M tokens)."""
    t = tables()
    return f"""
INSERT INTO "{t['model_pricing']}" (
    provider, model, currency, embedding_per_million, source_note
)
SELECT 'openai', 'text-embedding-3-large', 'USD', 0.13,
       'OpenAI public list price as of 2026-04; chat model rates must be entered by Super Admin'
WHERE NOT EXISTS (
    SELECT 1 FROM "{t['model_pricing']}"
    WHERE provider = 'openai' AND model = 'text-embedding-3-large' AND effective_to IS NULL
);
"""


def _alter_usage_columns_sql() -> str:
    """Non-destructive columns. Usage and cost rows are never dropped."""
    t = tables()
    usage = t["ai_usage"]
    return f"""
ALTER TABLE "{usage}" ADD COLUMN IF NOT EXISTS reasoning_effort TEXT NULL;
ALTER TABLE "{usage}" ADD COLUMN IF NOT EXISTS processing_job_ref TEXT NULL;
"""


def ensure_app_schema() -> None:
    """Create catalog/identity/usage tables once per process. Non-destructive."""
    global _schema_ready
    if _schema_ready:
        return
    from utils.neon_utils import get_chat_threads_table_name

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(_sql())
            cur.execute(_alter_chat_threads_sql(get_chat_threads_table_name()))
            cur.execute(_alter_usage_columns_sql())
            cur.execute(_seed_embedding_price_sql())
        conn.commit()
        _schema_ready = True
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def schema_status() -> dict[str, Any]:
    """Return whether the catalog schema can be reached (for admin diagnostics)."""
    try:
        ensure_app_schema()
        return {"ok": True, "prefix": table_prefix(), "version": SCHEMA_VERSION}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}
