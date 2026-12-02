"""Administrator catalog, processing, and permission management."""

from __future__ import annotations

import streamlit as st

from utils.admin_ui import render_admin_home
from utils.app_state import bootstrap
from utils.db_schema import ensure_app_schema
from utils.identity import AuthorizationError, is_admin, require_authenticated_hays_user
from utils.login_landing import render_hays_app_header
from utils.ui_theme import inject_gpt_inspired_layout_css


def _render_nav() -> None:
    with st.sidebar:
        if st.button("Home", key="admin_nav_home", width="stretch"):
            st.switch_page("app.py")
        if st.button("Spec Checklist", key="admin_nav_checklist", width="stretch"):
            st.switch_page("pages/spec_checklist.py")
        if st.button("Admin analytics", key="admin_nav_analytics", width="stretch"):
            st.switch_page("pages/admin_analytics.py")


def main() -> None:
    st.set_page_config(
        page_title="Admin · Hays Specifications Assistant",
        page_icon="img/favicon.ico",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    user = require_authenticated_hays_user()
    bootstrap()
    try:
        ensure_app_schema()
    except Exception as exc:
        st.error(f"Database schema is not ready: {exc}")
        st.stop()
    inject_gpt_inspired_layout_css()
    if not user or not is_admin(user):
        st.error("Administrator access is required.")
        st.stop()
    _render_nav()
    render_hays_app_header()
    st.title("Administrator")
    try:
        render_admin_home()
    except AuthorizationError as exc:
        st.error(str(exc))


if __name__ == "__main__":
    main()
