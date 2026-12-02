"""Database-backed identity and authorization. Auth0 authenticates; this module authorizes."""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st
from psycopg2.extras import RealDictCursor

from utils.auth0_utils import (
    display_email_verification_ui,
    get_user_email,
    get_user_info,
    is_email_verified,
    is_user_access_allowed,
    is_user_logged_in,
    logout_button,
)
from utils.db_schema import ensure_app_schema, tables
from utils.login_landing import render_logged_out_page
from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

ROLE_SUPER_ADMIN = "super_admin"
ROLE_ADMIN = "admin"
USER_STATUS_ACTIVE = "active"

_SESSION_USER_KEY = "app_user_record"
_SESSION_ADMINS_KEY = "app_admin_assignments"


class AuthorizationError(PermissionError):
    """Raised when a privileged operation is denied."""


def _connect():
    conn = get_neon_connection()
    if conn is None:
        raise RuntimeError("Could not connect to the Neon database.")
    return conn


def _auth0_section() -> Mapping[str, Any]:
    try:
        auth = st.secrets.get("auth") or {}
        if isinstance(auth, Mapping):
            inner = auth.get("auth0") or {}
            if isinstance(inner, Mapping):
                return inner
    except Exception:
        pass
    return {}


def _list_secret(section: Mapping[str, Any], key: str) -> list[str]:
    raw = section.get(key) if section else None
    if raw is None:
        try:
            raw = st.secrets.get(key)
        except Exception:
            raw = None
    if not raw:
        return []
    try:
        items = list(raw)
    except TypeError:
        return [str(raw).strip()] if str(raw).strip() else []
    return [str(item).strip() for item in items if str(item).strip()]


def _issuer_from_claims(info: dict[str, Any]) -> str:
    iss = str(info.get("iss") or "").strip()
    if iss:
        return iss.rstrip("/") + "/"
    domain = str(_auth0_section().get("domain") or "").strip().rstrip("/")
    if domain:
        if domain.startswith("http"):
            return domain.rstrip("/") + "/"
        return f"https://{domain}/"
    return "auth0"


def identity_key_from_session() -> tuple[str, str] | None:
    """Return (issuer, subject) from the Auth0 session, or None."""
    if not is_user_logged_in():
        return None
    info = get_user_info() or {}
    sub = str(info.get("sub") or "").strip()
    if not sub:
        return None
    return _issuer_from_claims(info), sub


def _connection_claim(info: dict[str, Any]) -> str | None:
    for key in ("connection", "https://auth0.com/connection", "auth0_connection"):
        value = info.get(key)
        if value:
            return str(value).strip()
    return None


def _connection_allowed(info: dict[str, Any]) -> tuple[bool, str]:
    allowed = _list_secret(_auth0_section(), "ALLOWED_CONNECTIONS")
    if not allowed:
        return True, ""
    claimed = _connection_claim(info)
    if not claimed:
        return False, (
            "This session does not include an identity-connection claim. "
            "Ask IT to send the Auth0 connection name, or leave ALLOWED_CONNECTIONS empty until then."
        )
    if claimed not in allowed:
        return False, "This identity connection is not approved for Hays Specifications Assistant."
    return True, ""


def _fetch_user(issuer: str, subject: str) -> dict[str, Any] | None:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{t['users']}"
                    WHERE issuer = %s AND subject = %s""",
                (issuer, subject),
            )
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        _return_connection(conn)


def upsert_user_from_session() -> dict[str, Any] | None:
    """Insert or update the app user from verified Auth0 claims. Identity key is issuer+sub."""
    key = identity_key_from_session()
    if not key:
        return None
    issuer, subject = key
    info = get_user_info() or {}
    email = (get_user_email() or "").strip().lower()
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['users']}"
                    (issuer, subject, email, name, nickname, picture_url, email_verified, last_login_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (issuer, subject) DO UPDATE SET
                        email = EXCLUDED.email,
                        name = EXCLUDED.name,
                        nickname = EXCLUDED.nickname,
                        picture_url = EXCLUDED.picture_url,
                        email_verified = EXCLUDED.email_verified,
                        last_login_at = now(),
                        updated_at = now()
                    RETURNING *""",
                (
                    issuer,
                    subject,
                    email,
                    info.get("name"),
                    info.get("nickname") or info.get("preferred_username"),
                    info.get("picture"),
                    bool(info.get("email_verified") is True),
                ),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row) if row else None
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _active_admin_rows(user_id: str) -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{t['admins']}"
                    WHERE user_id = %s AND active AND revoked_at IS NULL""",
                (user_id,),
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def _any_active_super_admin() -> bool:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT 1 FROM "{t['admins']}"
                    WHERE role = %s AND active AND revoked_at IS NULL LIMIT 1""",
                (ROLE_SUPER_ADMIN,),
            )
            return cur.fetchone() is not None
    finally:
        _return_connection(conn)


def bootstrap_emails() -> list[str]:
    auth = {}
    try:
        auth = st.secrets.get("auth") or {}
    except Exception:
        auth = {}
    section = auth if isinstance(auth, Mapping) else {}
    emails = _list_secret(section, "SUPER_ADMIN_EMAILS")
    if not emails:
        emails = _list_secret(_auth0_section(), "SUPER_ADMIN_EMAILS")
    return [e.strip().lower() for e in emails]


def maybe_bootstrap_super_admin(user: dict[str, Any]) -> None:
    """Grant Super Admin once, only when none exists and the email is in secrets."""
    email = str(user.get("email") or "").strip().lower()
    if not email or email not in bootstrap_emails():
        return
    if _any_active_super_admin():
        return
    grant_admin_role(
        target_user_id=str(user["id"]),
        role=ROLE_SUPER_ADMIN,
        scope_type="all",
        scope_id=None,
        granted_by_user_id=str(user["id"]),
    )


def grant_admin_role(
    *,
    target_user_id: str,
    role: str,
    scope_type: str = "all",
    scope_id: str | None = None,
    granted_by_user_id: str | None = None,
) -> dict[str, Any]:
    if role not in {ROLE_ADMIN, ROLE_SUPER_ADMIN}:
        raise ValueError("Invalid role")
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""INSERT INTO "{t['admins']}"
                    (user_id, role, scope_type, scope_id, granted_by)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING *""",
                (target_user_id, role, scope_type, scope_id, granted_by_user_id),
            )
            row = cur.fetchone()
        conn.commit()
        return dict(row)
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def revoke_admin_assignment(assignment_id: str, *, actor_user_id: str) -> bool:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT role FROM "{t['admins']}"
                    WHERE id = %s AND active AND revoked_at IS NULL""",
                (assignment_id,),
            )
            row = cur.fetchone()
            if not row:
                return False
            if row[0] == ROLE_SUPER_ADMIN:
                cur.execute(
                    f"""SELECT count(*) FROM "{t['admins']}"
                        WHERE role = %s AND active AND revoked_at IS NULL""",
                    (ROLE_SUPER_ADMIN,),
                )
                if int(cur.fetchone()[0]) <= 1:
                    raise AuthorizationError("Cannot revoke the last active Super Admin.")
            cur.execute(
                f"""UPDATE "{t['admins']}"
                    SET active = false, revoked_at = now(), updated_at = now()
                    WHERE id = %s""",
                (assignment_id,),
            )
        conn.commit()
        return True
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def current_user() -> dict[str, Any] | None:
    return st.session_state.get(_SESSION_USER_KEY)


def current_admin_assignments() -> list[dict[str, Any]]:
    return list(st.session_state.get(_SESSION_ADMINS_KEY) or [])


def refresh_authorization() -> dict[str, Any] | None:
    """Re-read user + admin rows. Call on every privileged page/operation."""
    user = upsert_user_from_session()
    if not user or str(user.get("status") or "") != USER_STATUS_ACTIVE:
        st.session_state.pop(_SESSION_USER_KEY, None)
        st.session_state.pop(_SESSION_ADMINS_KEY, None)
        return None
    st.session_state[_SESSION_USER_KEY] = user
    st.session_state[_SESSION_ADMINS_KEY] = _active_admin_rows(str(user["id"]))
    return user


def is_super_admin(user: dict[str, Any] | None = None) -> bool:
    uid = str((user or current_user() or {}).get("id") or "")
    if not uid:
        return False
    rows = current_admin_assignments() if user is None or user is current_user() else _active_admin_rows(uid)
    return any(r.get("role") == ROLE_SUPER_ADMIN for r in rows)


def is_admin(user: dict[str, Any] | None = None) -> bool:
    if is_super_admin(user):
        return True
    uid = str((user or current_user() or {}).get("id") or "")
    if not uid:
        return False
    rows = current_admin_assignments() if user is None or user is current_user() else _active_admin_rows(uid)
    return any(r.get("role") == ROLE_ADMIN for r in rows)


def admin_scopes(user: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    uid = str((user or current_user() or {}).get("id") or "")
    if not uid:
        return []
    if user is None or user is current_user():
        return current_admin_assignments()
    return _active_admin_rows(uid)


def can_manage_department(department_id: str | None, user: dict[str, Any] | None = None) -> bool:
    if is_super_admin(user):
        return True
    for row in admin_scopes(user):
        if row.get("role") not in {ROLE_ADMIN, ROLE_SUPER_ADMIN}:
            continue
        if row.get("scope_type") == "all":
            return True
        if department_id and row.get("scope_type") == "department" and str(row.get("scope_id")) == str(department_id):
            return True
    return False


def can_manage_project(
    project_id: str | None,
    department_id: str | None = None,
    user: dict[str, Any] | None = None,
) -> bool:
    if can_manage_department(department_id, user):
        return True
    for row in admin_scopes(user):
        if (
            project_id
            and row.get("scope_type") == "project"
            and str(row.get("scope_id")) == str(project_id)
        ):
            return True
    return False


def require_admin() -> dict[str, Any]:
    user = current_user() or refresh_authorization()
    if not user or not is_admin(user):
        raise AuthorizationError("Administrator access is required.")
    return user


def require_super_admin() -> dict[str, Any]:
    user = current_user() or refresh_authorization()
    if not user or not is_super_admin(user):
        raise AuthorizationError("Super Admin access is required.")
    return user


def list_users(limit: int = 200) -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT id, email, name, status, last_login_at, created_at
                    FROM "{t['users']}" ORDER BY last_login_at DESC NULLS LAST LIMIT %s""",
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def find_user_by_email(email: str) -> dict[str, Any] | None:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT * FROM "{t['users']}" WHERE lower(email) = lower(%s)
                    ORDER BY last_login_at DESC NULLS LAST LIMIT 1""",
                (email.strip(),),
            )
            row = cur.fetchone()
        return dict(row) if row else None
    finally:
        _return_connection(conn)


def list_all_admin_assignments() -> list[dict[str, Any]]:
    ensure_app_schema()
    t = tables()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT a.*, u.email, u.name
                    FROM "{t['admins']}" a
                    JOIN "{t['users']}" u ON u.id = a.user_id
                    ORDER BY a.granted_at DESC"""
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _return_connection(conn)


def save_last_catalog_selection(
    user_id: str,
    department_id: str | None,
    project_id: str | None,
    document_id: str | None,
) -> None:
    t = tables()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""UPDATE "{t['users']}"
                    SET last_department_id = %s, last_project_id = %s,
                        last_document_id = %s, updated_at = now()
                    WHERE id = %s""",
                (department_id, project_id, document_id, user_id),
            )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
    finally:
        _return_connection(conn)


def _deny_page(message: str) -> None:
    st.error(message)
    logout_button("Log out", width="stretch")
    st.stop()


def require_authenticated_hays_user() -> dict[str, Any] | None:
    """Gate every protected page. Returns the user row or stops the script."""
    if not is_user_logged_in():
        render_logged_out_page()
        st.stop()

    if not is_email_verified():
        display_email_verification_ui()
        st.stop()

    info = get_user_info() or {}
    ok_conn, conn_msg = _connection_allowed(info)
    if not ok_conn:
        _deny_page(conn_msg)

    if not is_user_access_allowed():
        _deny_page(
            "Access denied. Sign in with an authorized Hays organizational account. "
            "If you believe you should have access, contact sesha.kalyanam@hayselectrical.com."
        )

    try:
        user = refresh_authorization()
    except Exception as exc:
        _deny_page(f"Could not load your account record. {exc}")
        return None

    if not user:
        _deny_page("Your account is not active.")

    try:
        maybe_bootstrap_super_admin(user)
        if user:
            st.session_state[_SESSION_ADMINS_KEY] = _active_admin_rows(str(user["id"]))
    except Exception:
        pass
    return user
