"""Saved responses and citation metadata. Images are rendered later, not stored."""

from __future__ import annotations

import io
import zipfile
from typing import Any

from utils.pdf_citation_viewer import extract_source_citations, parse_pdf_name_from_source_line
from utils.pdf_highlight import COORDINATE_SYSTEM, claims_for_source, locate_highlight_boxes

MAX_EXPORT_IMAGES = 24


def unpack_collected_entry(entry: Any) -> tuple:
    """Support legacy tuples and metadata dicts."""
    if isinstance(entry, dict):
        return (
            entry.get("question"),
            entry.get("prompt"),
            entry.get("answer") or "",
            entry.get("entry_id") or "",
            entry.get("source_message_index"),
        )
    if isinstance(entry, (tuple, list)) and len(entry) >= 5:
        return entry[0], entry[1], entry[2], entry[3], entry[4]
    if isinstance(entry, (tuple, list)) and len(entry) >= 3:
        return entry[0], entry[1], entry[2], "", None
    return None, None, "", "", None


def _section_from_line(line: str) -> str:
    import re

    match = re.search(r"\b\d{2}(?:\s+\d{2}){1,3}\b", line or "")
    return match.group(0) if match else ""


def build_collection_entry(
    *,
    question: str | None,
    prompt: str | None,
    answer: str,
    entry_id: str,
    message_index: int | None,
    filename: str | None,
    pdf_bytes: bytes | None,
    catalog_document_id: str | None,
    document_version_id: str | None,
    known_filenames: list[str] | None = None,
) -> dict[str, Any]:
    """Citation metadata captured when the response is saved. No image bytes."""
    citations: list[dict[str, Any]] = []
    names = known_filenames or ([filename] if filename else [])
    for index, citation in enumerate(extract_source_citations(answer), start=1):
        section = _section_from_line(citation.line)
        cited_name = parse_pdf_name_from_source_line(citation.line, names) or filename
        claims = claims_for_source(answer, section, citation.page, citation.page_end)
        pages = citation.source_pages()
        highlights: list[dict] = []
        if pdf_bytes and claims and (not cited_name or cited_name == filename):
            highlights = locate_highlight_boxes(pdf_bytes, pages, claims, section or None)
        citations.append(
            {
                "citation_id": f"{entry_id}-{index}",
                "line": citation.line,
                "page": citation.page,
                "page_end": citation.page_end or citation.page,
                "section": section,
                "filename": cited_name,
                "catalog_document_id": catalog_document_id,
                "document_version_id": document_version_id,
                "coordinate_system": COORDINATE_SYSTEM if highlights else None,
                "highlights": highlights,
            }
        )
    return {
        "entry_id": entry_id,
        "question": question,
        "prompt": prompt,
        "answer": answer,
        "source_message_index": message_index,
        "catalog_document_id": catalog_document_id,
        "document_version_id": document_version_id,
        "filename": filename,
        "citations": citations,
    }


def entry_citations(entry: Any) -> list[dict[str, Any]]:
    if isinstance(entry, dict):
        return list(entry.get("citations") or [])
    return []


def markdown_export(entries: list[Any]) -> str:
    blocks = []
    for entry in entries:
        question, prompt, answer, _entry_id, _index = unpack_collected_entry(entry)
        title = question or prompt or "Response"
        lines = [f"### {title}", "", answer or "", ""]
        for citation in entry_citations(entry):
            status = "available" if citation.get("document_version_id") else "metadata only"
            lines.append(
                f"- {citation.get('line') or 'Citation'} ({status})"
            )
        lines.append("---")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def evidence_status(version_row: dict[str, Any] | None) -> str:
    if not version_row:
        return "unavailable"
    if version_row.get("lifecycle_status") == "deleting":
        return "unavailable"
    if version_row.get("publication_status") != "published":
        return "unavailable"
    if not version_row.get("blob_id"):
        return "unavailable"
    return "ready"


def render_citation_png(citation: dict[str, Any]) -> tuple[bytes | None, str]:
    """PNG from the stored version, or a status string when it cannot be rendered."""
    from utils.catalog import get_blob_bytes, get_version_evidence_row
    from utils.evidence_render import render_page_png

    version_id = str(citation.get("document_version_id") or "")
    row = get_version_evidence_row(version_id)
    status = evidence_status(row)
    if status != "ready" or row is None:
        return None, "Evidence unavailable"
    pdf_bytes = get_blob_bytes(str(row["blob_id"]))
    if not pdf_bytes:
        return None, "Evidence unavailable"
    page = int(citation.get("page") or 1)
    highlights = citation.get("highlights") or []
    try:
        return render_page_png(pdf_bytes, page, highlights), "ready"
    except Exception:
        return None, "Evidence unavailable"


def iter_export_images(entries: list[Any]) -> list[tuple[str, bytes]]:
    """Render citation pages one at a time, capped for memory."""
    images: list[tuple[str, bytes]] = []
    for entry in entries:
        entry_id = unpack_collected_entry(entry)[3] or "response"
        for citation in entry_citations(entry):
            if len(images) >= MAX_EXPORT_IMAGES:
                return images
            png, status = render_citation_png(citation)
            if status != "ready" or not png:
                continue
            citation_id = citation.get("citation_id") or "citation"
            page = citation.get("page") or 1
            images.append((f"images/{entry_id}_{citation_id}_p{page}.png", png))
    return images


def load_user_collections(user_id: str | None) -> list[dict[str, Any]]:
    if not user_id:
        return []
    from psycopg2.extras import RealDictCursor

    from utils.db_schema import ensure_app_schema, tables
    from utils.neon_utils import _return_connection, get_neon_connection

    ensure_app_schema()
    conn = get_neon_connection()
    if conn is None:
        return []
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""SELECT entry_id, question, prompt, answer, catalog_document_id,
                           document_version_id, filename, citations, source_message_index
                    FROM "{tables()['response_collections']}"
                    WHERE app_user_id = %s
                    ORDER BY created_at""",
                (user_id,),
            )
            rows = []
            for row in cur.fetchall():
                item = dict(row)
                item["catalog_document_id"] = _text_id(item.get("catalog_document_id"))
                item["document_version_id"] = _text_id(item.get("document_version_id"))
                item["citations"] = item.get("citations") or []
                rows.append(item)
        return rows
    finally:
        _return_connection(conn)


def replace_user_collections(user_id: str | None, entries: list[Any]) -> None:
    """Replace this user's saved rows. Does not store images."""
    if not user_id:
        return
    from psycopg2.extras import Json, execute_values

    from utils.db_schema import ensure_app_schema, tables
    from utils.neon_utils import _return_connection, _safe_rollback, get_neon_connection

    ensure_app_schema()
    table = tables()["response_collections"]
    conn = get_neon_connection()
    if conn is None:
        return
    payload = []
    for entry in entries:
        if not isinstance(entry, dict):
            question, prompt, answer, entry_id, message_index = unpack_collected_entry(entry)
            entry = {
                "entry_id": entry_id,
                "question": question,
                "prompt": prompt,
                "answer": answer,
                "source_message_index": message_index,
                "citations": [],
            }
        if not entry.get("entry_id"):
            continue
        payload.append(
            (
                user_id,
                entry.get("entry_id"),
                entry.get("question"),
                entry.get("prompt"),
                entry.get("answer") or "",
                entry.get("catalog_document_id"),
                entry.get("document_version_id"),
                entry.get("filename"),
                Json(_citations_without_images(entry.get("citations") or [])),
                entry.get("source_message_index"),
            )
        )
    try:
        with conn.cursor() as cur:
            cur.execute(f"""DELETE FROM "{table}" WHERE app_user_id = %s""", (user_id,))
            if payload:
                execute_values(
                    cur,
                    f"""INSERT INTO "{table}"
                        (app_user_id, entry_id, question, prompt, answer, catalog_document_id,
                         document_version_id, filename, citations, source_message_index)
                        VALUES %s""",
                    payload,
                    template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                )
        conn.commit()
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _return_connection(conn)


def _citations_without_images(citations: list[dict]) -> list[dict]:
    cleaned = []
    for citation in citations:
        item = {key: value for key, value in citation.items() if key not in {"png", "image", "screenshot"}}
        highlights = []
        for box in item.get("highlights") or []:
            highlights.append({key: value for key, value in box.items() if not _looks_like_image(value)})
        item["highlights"] = highlights
        cleaned.append(item)
    return cleaned


def _looks_like_image(value: Any) -> bool:
    if isinstance(value, (bytes, bytearray)):
        return True
    if isinstance(value, str) and value.startswith("data:image"):
        return True
    return False


def _text_id(value: Any) -> str | None:
    return str(value) if value else None


def build_evidence_zip(entries: list[Any], images: list[tuple[str, bytes]]) -> bytes:
    """ZIP of the markdown export plus rendered PNGs. Caller supplies in-memory images."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("responses.md", markdown_export(entries))
        for name, payload in images[:MAX_EXPORT_IMAGES]:
            archive.writestr(name, payload)
        if len(images) > MAX_EXPORT_IMAGES:
            archive.writestr(
                "note.txt",
                f"Image export stopped at {MAX_EXPORT_IMAGES} pages to limit memory use.",
            )
    return buffer.getvalue()
