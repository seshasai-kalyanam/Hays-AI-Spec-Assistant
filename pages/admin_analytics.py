"""Administrator usage and catalog analytics."""

from __future__ import annotations

import csv
import io
from datetime import timedelta

import streamlit as st

from utils.analytics import catalog_counts, usage_by_day, usage_rows_for_export, usage_summary, utcnow
from utils.app_state import bootstrap
from utils.db_schema import ensure_app_schema
from utils.identity import is_admin, is_super_admin, require_authenticated_hays_user
from utils.login_landing import render_hays_app_header
from utils.ui_theme import inject_gpt_inspired_layout_css


def main() -> None:
    st.set_page_config(
        page_title="Analytics · Hays Specifications Assistant",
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

    with st.sidebar:
        if st.button("Home", key="an_home", width="stretch"):
            st.switch_page("app.py")
        if st.button("Admin catalog", key="an_admin", width="stretch"):
            st.switch_page("pages/admin.py")

    render_hays_app_header()
    st.title("Usage analytics")
    st.caption(
        "Totals come from the AI usage ledger. Chat content is not shown here. "
        "Costs are estimated API spend, not invoices."
    )
    if not is_super_admin(user):
        st.caption("Figures are application-wide for catalog resources you can administer.")

    period = st.selectbox("Range", ["Last 7 days", "Last 30 days", "Last 90 days", "All time"])
    end = utcnow()
    start = None
    if period == "Last 7 days":
        start = end - timedelta(days=7)
    elif period == "Last 30 days":
        start = end - timedelta(days=30)
    elif period == "Last 90 days":
        start = end - timedelta(days=90)

    counts = catalog_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Users", int(counts.get("users") or 0))
    c2.metric("Departments", int(counts.get("departments") or 0))
    c3.metric("Projects", int(counts.get("projects") or 0))
    c4.metric("Published documents", int(counts.get("published_documents") or 0))

    summary = usage_summary(start=start, end=end)
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("AI responses", int(summary.get("responses") or 0))
    s2.metric("Chat spend (est.)", f"${float(summary.get('chat_cost') or 0):.4f}")
    s3.metric("Ingestion spend (est.)", f"${float(summary.get('ingestion_cost') or 0):.4f}")
    s4.metric("Total tracked AI spend", f"${float(summary.get('total_cost') or 0):.4f}")
    st.caption(
        f"Input tokens: {int(summary.get('input_tokens') or 0):,} · "
        f"Output tokens: {int(summary.get('output_tokens') or 0):,} · "
        f"Sessions: {int(counts.get('sessions') or 0)}"
    )

    daily = usage_by_day(start=start, end=end)
    if daily:
        st.bar_chart(
            {
                "day": [str(r["day"])[:10] for r in daily],
                "cost_usd": [float(r["cost_usd"] or 0) for r in daily],
            },
            x="day",
            y="cost_usd",
        )

    rows = usage_rows_for_export(start=start, end=end)
    if rows:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        st.download_button(
            "Download usage CSV",
            data=buf.getvalue(),
            file_name="hays_ai_usage.csv",
            mime="text/csv",
        )


if __name__ == "__main__":
    main()
