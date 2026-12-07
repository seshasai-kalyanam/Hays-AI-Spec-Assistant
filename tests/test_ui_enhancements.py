"""Targeted checks for published models, electrical ranking, collections, and deletion."""

from __future__ import annotations

import io
import zipfile

import pytest

from utils.collections import (
    build_collection_entry,
    build_evidence_zip,
    markdown_export,
    unpack_collected_entry,
)
from utils.deletion import ids_without_live_references
from utils.electrical_retrieval import (
    apply_electrical_preference,
    prefer_electrical,
    retrieval_query,
    trade_intent,
)
from utils.identity import AuthorizationError
from utils.llm_prompts import OPENAI_DEFAULT_MODEL, OPENAI_FAST_MODEL, build_pdf_chat_system_prompt
from utils.model_settings import default_chat_config, publish_chat_config, validate_selection


def test_unconfigured_default_is_sol_low():
    cfg = default_chat_config()
    assert cfg["model"] == OPENAI_DEFAULT_MODEL
    assert "sol" in cfg["model"]
    assert cfg["effort"] == "low"
    assert cfg["version"] == 0


def test_validate_rejects_unknown_model_and_effort():
    model, effort = validate_selection(OPENAI_FAST_MODEL, "High")
    assert model == OPENAI_FAST_MODEL
    assert effort == "high"
    with pytest.raises(ValueError):
        validate_selection("gpt-invented", "low")
    with pytest.raises(ValueError):
        validate_selection(OPENAI_DEFAULT_MODEL, "maximum")


def test_publish_denies_non_super_admin(monkeypatch):
    def _deny():
        raise AuthorizationError("Super Admin access is required.")

    monkeypatch.setattr("utils.identity.require_super_admin", _deny)
    monkeypatch.setattr("utils.audit.write_audit", lambda **_kwargs: None)
    with pytest.raises(AuthorizationError):
        publish_chat_config(OPENAI_DEFAULT_MODEL, "low")


def test_electrical_prompt_and_ambiguous_ranking():
    prompt = build_pdf_chat_system_prompt().lower()
    assert "do not invent an electrical requirement" not in prompt
    assert trade_intent("what are the installation requirements?") == "ambiguous"
    assert trade_intent("what does the mechanical spec say about pumps?") == "other"
    assert trade_intent("panelboard grounding") == "electrical"
    assert prefer_electrical("ductwork insulation") is False
    expanded = retrieval_query("what are the installation requirements?")
    assert "Division 26" in expanded
    assert retrieval_query("mechanical pump requirements") == "mechanical pump requirements"
    ranked = apply_electrical_preference(
        [(("mech", 1), 1.0), (("elec", 2), 1.0)],
        {("mech", 1): ("23 05 00", "HVAC"), ("elec", 2): ("26 05 19", "Low-Voltage Electrical Power Conductors")},
    )
    assert ranked[0][0] == ("elec", 2)
    assert {key for key, _score in ranked} == {("mech", 1), ("elec", 2)}


def test_collection_metadata_has_no_images_and_legacy_unpacks():
    entry = build_collection_entry(
        question="Wire size?",
        prompt="Wire size?",
        answer="Use copper.\n\n**Sources**\nSource 1: Section 26 05 19, Page 4, sample.pdf",
        entry_id="abc",
        message_index=3,
        filename="sample.pdf",
        pdf_bytes=None,
        catalog_document_id="doc-1",
        document_version_id="ver-1",
        known_filenames=["sample.pdf"],
    )
    assert entry["document_version_id"] == "ver-1"
    assert entry["citations"]
    assert entry["citations"][0]["page"] == 4
    assert entry["citations"][0]["highlights"] == []
    blob = str(entry)
    assert "base64" not in blob
    assert "png" not in blob
    question, prompt, answer, entry_id, index = unpack_collected_entry(("Q", "Q", "A"))
    assert question == "Q" and answer == "A" and entry_id == "" and index is None
    text = markdown_export([entry])
    archive = build_evidence_zip([entry], [])
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        assert "responses.md" in zipped.namelist()
        assert zipped.read("responses.md").decode().startswith(text[:8]) or "Wire size?" in zipped.read("responses.md").decode()


def test_shared_assets_are_not_deleted():
    assert ids_without_live_references(["a", "b", "a", ""], {"b"}) == ["a"]


def test_page_png_stays_in_memory():
    import io

    import pypdfium2 as pdfium

    from utils.evidence_render import render_page_png

    document = pdfium.PdfDocument.new()
    try:
        document.new_page(200, 200)
        buffer = io.BytesIO()
        document.save(buffer)
    finally:
        document.close()
    png = render_page_png(buffer.getvalue(), 1, [])
    assert png.startswith(b"\x89PNG")


def test_continuous_viewer_handles_zoom_without_browser_zoom():
    from pathlib import Path

    html = Path("utils/pdf_viewer_frontend/index.html").read_text(encoding="utf-8")
    lib = Path("utils/pdf_viewer_frontend/streamlit-component-lib.js").read_text(encoding="utf-8")
    assert "event.ctrlKey" in html
    assert "preventDefault" in html
    assert "grabbing" in html
    assert "Fit" in html
    assert "setComponentReady" in html
    assert "streamlit:componentReady" in lib
    assert "apiVersion: 1" in lib
