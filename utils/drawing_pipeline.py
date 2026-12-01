"""End-to-end Review Drawing pipeline: extract, analyze plans, classify symbols, store."""

from __future__ import annotations

from typing import Any, Callable

from utils import drawing_store as store
from utils.drawing_devices import analyze_plans
from utils.drawing_extract import extract_document, open_pdf
from utils.drawing_vision import BATCH_SIZE, classify_batch, find_legend_page, legend_tiles

MAX_SIGNATURES = 240
StatusFn = Callable[[str], None]


def _say(on_status: StatusFn | None, message: str) -> None:
    if on_status:
        on_status(message)


def classify_pending_symbols(
    data: bytes,
    document_id: str,
    client: Any,
    model: str,
    on_status: StatusFn | None = None,
) -> None:
    """Classify every symbol shape not yet judged for this document (idempotent, resumable)."""
    exemplars = store.pending_symbol_exemplars(document_id)[:MAX_SIGNATURES]
    if not exemplars:
        return
    doc = open_pdf(data)
    sheets = store.load_sheets(document_id)
    legend_page = find_legend_page(sheets)
    legend = legend_tiles(doc, legend_page) if legend_page else []
    page_types = {s["page_number"]: s["sheet_type"] for s in sheets}
    exemplars.sort(key=lambda e: -e["instances"])
    batches = [exemplars[i : i + BATCH_SIZE] for i in range(0, len(exemplars), BATCH_SIZE)]
    for number, batch in enumerate(batches, start=1):
        _say(on_status, f"Identifying symbols against the legend: batch {number} of {len(batches)}…")
        results = classify_batch(client, model, document_id, legend, doc, batch, page_types)
        store.save_symbol_classes(document_id, results)


def process_pdf(
    name: str,
    data: bytes,
    uploaded_by: str | None,
    client: Any,
    model: str,
    on_status: StatusFn | None = None,
) -> dict[str, Any]:
    """Return the stored document for these bytes, extracting and classifying when needed."""
    pdf_hash = store.file_hash(data)
    stored = store.find_ready_document(pdf_hash)
    reused = stored is not None
    if stored is None:
        _say(on_status, f"Reading text, rooms and lighting tags in {name}…")
        extraction = extract_document(data)
        _say(on_status, "Finding room boundaries and candidate device symbols on plan sheets…")
        analysis = analyze_plans(data, extraction)
        _say(on_status, "Saving results…")
        document_id = store.save_extraction(pdf_hash, name, uploaded_by, extraction, analysis)
        stored = {"document_id": document_id, "file_name": name, "page_count": extraction["page_count"]}
    document_id = stored["document_id"]
    if store.count_unclassified(document_id):
        classify_pending_symbols(data, document_id, client, model, on_status)
    return {**stored, "file_name": name, "reused": reused, "file_hash": pdf_hash}
