"""Review Drawing — upload construction drawings, extract their data, and ask questions with evidence."""

from __future__ import annotations

import io
import re
from typing import Any

import pandas as pd
import streamlit as st

from utils.auth0_utils import get_user_email
from utils.config_vars import DEFAULT_CHAT_MODEL
from utils.drawing_cost import record_usage, usage_from_response
from utils.drawing_evidence import render_evidence
from utils.drawing_pipeline import process_pdf
from utils.drawing_store import (
    DrawingStoreUnavailable,
    file_hash,
    load_device_counts,
    load_device_rows,
    load_regions,
    load_rooms,
    load_sheets,
    load_usage,
)
from utils.llm_errors import format_llm_error
from utils.login_landing import render_guest_email_gate
from utils.openai_client import get_cached_openai_client, stream_chat_reply
from utils.top_nav import render_top_menu
from utils.ui_theme import inject_gpt_inspired_layout_css

PDF_TYPES = ["pdf"]
IMAGE_TYPES = ["png", "jpg", "jpeg", "tif", "tiff"]
HISTORY_TURNS = 6
CONTEXT_ROW_LIMIT = 500
EVIDENCE_COLUMNS = 2
CITATION_RE = re.compile(r"\[E(\d+)\]")

SYSTEM_PROMPT = """
You are an electrical drawing review assistant. Answer only from the DRAWING DATA supplied with
each question. It lists device counts per room that were read from the uploaded drawings.

Rules:
- Quote counts exactly as listed. Never estimate, recount or add counts that are not listed.
- Each count row starts with an evidence id such as E3. After every count or fact you take from a
  row, write that id in square brackets, for example "L8: 6 [E3]". Cite only ids that appear in
  the data.
- For a room question, answer with a heading per group (for example Lighting, Power) with the
  group total (the sum of the listed counts in that group for that room), then one bullet per
  category. Use the category names exactly as listed.
- Name the room (number and name) and say which uploaded drawing the count comes from when more
  than one drawing is loaded.
- Lighting fixtures such as L8 are exact counts of room-tagged labels. Other devices were found
  by recognizing symbols against the drawing legend, so mention that briefly when it matters.
  Devices drawn only as text (for example some wall switches or exit signs) may be missing; if
  asked about a device type that is not listed, say it was not detected rather than guessing.
- If the data does not answer the question, say so in one or two sentences.
""".strip()


def _init_state() -> None:
    st.session_state.setdefault("drawing_docs", {})
    st.session_state.setdefault("drawing_bytes", {})
    st.session_state.setdefault("drawing_file_hashes", {})
    st.session_state.setdefault("drawing_messages", [])


def _display_text(text: str) -> str:
    return text.replace("$", "＄")


def _upload_hash(uploaded: Any) -> tuple[str, bytes]:
    data = uploaded.getvalue()
    known = st.session_state.drawing_file_hashes.get(uploaded.file_id)
    if known is None:
        known = file_hash(data)
        st.session_state.drawing_file_hashes[uploaded.file_id] = known
    return known, data


def _ensure_processed(uploaded: Any) -> None:
    pdf_hash, data = _upload_hash(uploaded)
    if pdf_hash in st.session_state.drawing_docs:
        return
    model = st.session_state.get("selected_model", DEFAULT_CHAT_MODEL)
    with st.status(f"Reading {uploaded.name}…", expanded=True) as status:
        info = process_pdf(
            uploaded.name, data, get_user_email(), get_cached_openai_client(), model,
            on_status=lambda message: status.update(label=message),
        )
        status.update(label=f"{uploaded.name} is ready", state="complete", expanded=False)
    st.session_state.drawing_docs[pdf_hash] = info
    st.session_state.drawing_bytes[pdf_hash] = data


def _render_uploader() -> list[dict[str, Any]]:
    """Upload widget; returns the documents for the files currently in it."""
    files = st.file_uploader(
        "Upload drawings (PDF is the primary format; upload several to compare them)",
        type=PDF_TYPES + IMAGE_TYPES,
        accept_multiple_files=True,
        key="drawing_uploader",
    )
    pdfs = [f for f in files or [] if f.name.lower().endswith(".pdf")]
    images = [f for f in files or [] if not f.name.lower().endswith(".pdf")]
    if images:
        st.info(
            "Image files are accepted, but device recognition for images is not built yet: "
            + ", ".join(f.name for f in images)
        )
    documents = []
    try:
        for uploaded in pdfs:
            _ensure_processed(uploaded)
            documents.append(st.session_state.drawing_docs[_upload_hash(uploaded)[0]])
    except DrawingStoreUnavailable as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(format_llm_error(exc))
    return documents


def _count_frame(counts: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(counts)
    frame["room_name"] = frame["room_name"].fillna("")
    return frame.rename(columns={
        "room_number": "Room", "room_name": "Name", "page_number": "Page",
        "group_name": "Group", "category": "Device", "device_count": "Count",
    })


def _render_document_overview(info: dict[str, Any]) -> None:
    document_id = info["document_id"]
    caption = "Loaded from saved results" if info.get("reused") else "Analyzed just now"
    with st.expander(f"{info['file_name']} · {info['page_count']} pages", expanded=False):
        st.caption(caption)
        devices_tab, rooms_tab, sheets_tab = st.tabs(["Devices by room", "Rooms", "Sheets"])
        with devices_tab:
            counts = load_device_counts(document_id)
            if counts:
                st.dataframe(_count_frame(counts), hide_index=True, width="stretch")
            else:
                st.caption("No devices were found on the plan sheets.")
        with rooms_tab:
            st.dataframe(pd.DataFrame(load_rooms(document_id)), hide_index=True, width="stretch")
        with sheets_tab:
            st.dataframe(pd.DataFrame(load_sheets(document_id)), hide_index=True, width="stretch")


def _render_overview(documents: list[dict[str, Any]]) -> None:
    try:
        for info in documents:
            _render_document_overview(info)
    except DrawingStoreUnavailable as exc:
        st.error(str(exc))


def _matching_rooms(question: str, rooms: list[dict[str, Any]]) -> set[str]:
    """Room numbers the question refers to, by number, full name, or a name code like 208B."""
    lowered = question.lower()
    tokens = {t for t in re.findall(r"[a-z0-9]+", lowered) if any(c.isdigit() for c in t)}
    matched: set[str] = set()
    for room in rooms:
        number = room["room_number"].lower()
        name = (room.get("room_name") or "").lower()
        name_codes = {t for t in re.findall(r"[a-z0-9]+", name) if any(c.isdigit() for c in t)}
        if number in tokens or (name and name in lowered) or tokens & name_codes:
            matched.add(room["room_number"])
    return matched


def _evidence_rows(documents: list[dict[str, Any]], question: str) -> list[dict[str, Any]]:
    """Count rows for the context, numbered E1..En across all loaded drawings."""
    rows: list[dict[str, Any]] = []
    for info in documents:
        document_id = info["document_id"]
        counts = load_device_counts(document_id)
        wanted = _matching_rooms(question, load_rooms(document_id))
        for count in counts:
            if not wanted or count["room_number"] in wanted:
                rows.append({**count, "document_id": document_id, "file_name": info["file_name"],
                             "file_hash": info["file_hash"]})
    return rows


def _build_context(documents: list[dict[str, Any]], rows: list[dict[str, Any]]) -> str:
    if not documents:
        return "DRAWING DATA: no drawing has been uploaded."
    lines = ["DRAWING DATA"]
    for info in documents:
        sheets = ", ".join(
            f"p{s['page_number']} {s['sheet_type']}" for s in load_sheets(info["document_id"])
            if s["sheet_type"] in ("power_plan", "lighting_plan", "plan", "legend")
        )
        lines.append(f"DRAWING: {info['file_name']} (sheets: {sheets or 'none classified as plans'})")
    if len(rows) > CONTEXT_ROW_LIMIT:
        totals = pd.DataFrame(rows).groupby(["file_name", "group_name", "category"])["device_count"].sum()
        lines.append("Too many rows to list; totals per drawing, group and category (name a room for room counts):")
        lines += [f"{name} | {group} | {category} | total {count}" for (name, group, category), count in totals.items()]
        return "\n".join(lines)
    lines.append("COUNT ROWS: id | drawing | room | sheet page | group | category | count")
    for number, row in enumerate(rows, start=1):
        row["evidence_id"] = f"E{number}"
        room = f"{row['room_number']} ({row['room_name'] or 'unnamed'})"
        lines.append(
            f"E{number} | {row['file_name']} | {room} | page {row['page_number']} | "
            f"{row['group_name']} | {row['category']} | {row['device_count']}"
        )
    if not rows:
        lines.append("(no counted devices match the rooms asked about)")
    return "\n".join(lines)


def _model_messages(question: str, context: str) -> list[dict[str, str]]:
    history = [
        {"role": m["role"], "content": m["text"]}
        for m in st.session_state.drawing_messages[-HISTORY_TURNS:]
    ]
    return history + [{"role": "user", "content": f"{context}\n\nQuestion: {question}"}]


@st.cache_data(show_spinner=False, max_entries=96)
def _evidence_png(file_hash_value: str, document_id: str, room: str, page: int, category: str, _pdf: bytes) -> bytes | None:
    image = render_evidence(
        _pdf,
        {"room_number": room, "page_number": page, "category": category},
        load_regions(document_id),
        load_device_rows(document_id),
    )
    if image is None:
        return None
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _cited_evidence(reply: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {row.get("evidence_id"): row for row in rows}
    seen: list[dict[str, Any]] = []
    for match in CITATION_RE.finditer(reply):
        row = by_id.get(f"E{match.group(1)}")
        if row and row not in seen:
            seen.append(row)
    return seen


def _render_evidence(evidence: list[dict[str, Any]]) -> None:
    if not evidence:
        return
    with st.expander(f"Evidence from the drawing ({len(evidence)})", expanded=True):
        st.caption("Red boxes are the counted devices, numbered; the green box is the room area used.")
        for start in range(0, len(evidence), EVIDENCE_COLUMNS):
            columns = st.columns(EVIDENCE_COLUMNS)
            for column, row in zip(columns, evidence[start : start + EVIDENCE_COLUMNS]):
                png = _evidence_png(
                    row["file_hash"], row["document_id"], row["room_number"], row["page_number"],
                    row["category"], st.session_state.drawing_bytes[row["file_hash"]],
                )
                caption = (
                    f"{row['evidence_id']} · {row['file_name']} · room {row['room_number']} "
                    f"{row['room_name'] or ''} · page {row['page_number']} · {row['category']} × {row['device_count']}"
                )
                with column:
                    if png:
                        st.image(png, caption=_display_text(caption), width="stretch")
                    else:
                        st.caption(_display_text(caption + " (image not available)"))


def _render_history() -> None:
    for message in st.session_state.drawing_messages:
        with st.chat_message(message["role"]):
            st.markdown(_display_text(message["text"]))
            if message["role"] == "assistant":
                _render_answer_cost(message.get("cost", 0.0))
            _render_evidence(message.get("evidence", []))


def _render_answer_cost(cost: float) -> None:
    """Estimated chat cost of this one answer; zero when no usage was reported."""
    if cost > 0:
        st.caption(f"Cost of this answer: ＄{cost:.4f} (estimated, OpenAI standard rate)")


def _answer_question(question: str, documents: list[dict[str, Any]]) -> None:
    with st.chat_message("user"):
        st.markdown(_display_text(question))
    reply, evidence, cost = "", [], 0.0
    with st.chat_message("assistant"):
        placeholder = st.empty()
        try:
            rows = _evidence_rows(documents, question)
            context = _build_context(documents, rows)
            model = st.session_state.get("selected_model", DEFAULT_CHAT_MODEL)
            usage: list[Any] = []
            for reply in stream_chat_reply(
                get_cached_openai_client(), model, SYSTEM_PROMPT, _model_messages(question, context),
                on_usage=usage.append,
            ):
                placeholder.markdown(_display_text(reply))
            if usage and documents:
                cost = record_usage(documents[0]["document_id"], "chat", model, usage_from_response(usage[0]))
            _render_answer_cost(cost)
            evidence = _cited_evidence(reply, rows)
            _render_evidence(evidence)
        except DrawingStoreUnavailable as exc:
            reply = str(exc)
            placeholder.error(reply)
        except Exception as exc:
            reply = format_llm_error(exc)
            placeholder.error(reply)
    st.session_state.drawing_messages.append({"role": "user", "text": question})
    st.session_state.drawing_messages.append(
        {"role": "assistant", "text": reply, "evidence": evidence, "cost": cost}
    )


def _render_chat(documents: list[dict[str, Any]]) -> None:
    _render_history()
    question = st.chat_input("Ask about the uploaded drawings, for example: what devices are in Meeting Room 208B?")
    if question:
        _answer_question(question, documents)


def _render_cost(slot: Any, documents: list[dict[str, Any]]) -> None:
    """Estimated OpenAI cost of reading and questioning the loaded drawings."""
    if not documents:
        return
    try:
        usage = load_usage([d["document_id"] for d in documents])
    except Exception:
        return
    total = sum(float(row["cost_usd"] or 0.0) for row in usage)
    with slot.expander(f"Estimated OpenAI cost for these drawings: ＄{total:.2f}", expanded=False):
        if usage:
            frame = pd.DataFrame(usage).rename(columns={
                "purpose": "Step", "model": "Model", "calls": "Calls", "input_tokens": "Input tokens",
                "cached_tokens": "Cached tokens", "output_tokens": "Output tokens", "cost_usd": "Cost (USD)",
            })
            st.dataframe(frame, hide_index=True, width="stretch")
        st.caption(
            "Symbol recognition is billed once per drawing and reused on later uploads. "
            "Each question adds a small chat charge. Prices are OpenAI standard rates."
        )


def main() -> None:
    st.set_page_config(
        page_title="Review Drawing",
        page_icon="img/favicon.ico",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    if not render_guest_email_gate():
        st.stop()
    inject_gpt_inspired_layout_css()
    _init_state()

    render_top_menu()
    st.title("Review Drawing")
    cost_slot = st.empty()
    documents = _render_uploader()
    _render_overview(documents)
    _render_chat(documents)
    _render_cost(cost_slot, documents)


if __name__ == "__main__":
    main()
