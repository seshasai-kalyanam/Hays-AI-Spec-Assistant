"""Offline tests for catalog filename rules and cost math. No database or Auth0."""

from decimal import Decimal

import pytest

from utils.ai_usage import compute_cost_usd, format_cost_caption
from utils.catalog import sanitize_filename, validate_pdf_upload


def test_sanitize_filename_keeps_pdf_basename():
    assert sanitize_filename(r"C:\\uploads\\Section 26.pdf") == "Section 26.pdf"


def test_sanitize_filename_rejects_non_pdf():
    with pytest.raises(ValueError):
        sanitize_filename("notes.txt")


def test_validate_pdf_upload_requires_header():
    with pytest.raises(ValueError, match="not a PDF"):
        validate_pdf_upload("spec.pdf", b"not-a-pdf")


def test_validate_pdf_upload_accepts_header():
    name = validate_pdf_upload("spec.pdf", b"%PDF-1.7 fake")
    assert name == "spec.pdf"


def test_compute_cost_complete_chat():
    cost, status = compute_cost_usd(
        input_tokens=1_000_000,
        output_tokens=500_000,
        cached_input_tokens=0,
        input_rate=Decimal("2"),
        output_rate=Decimal("8"),
    )
    assert status == "complete"
    assert cost == Decimal("6")


def test_cached_tokens_not_double_counted():
    cost, status = compute_cost_usd(
        input_tokens=1000,
        cached_input_tokens=400,
        output_tokens=0,
        input_rate=Decimal("2"),
        cached_rate=Decimal("0.2"),
    )
    assert status == "complete"
    # 600 @ $2/M + 400 @ $0.20/M
    assert cost == Decimal("0.001280")


def test_reasoning_tokens_not_added_to_output():
    cost, status = compute_cost_usd(
        input_tokens=0,
        output_tokens=100,
        input_rate=Decimal("1"),
        output_rate=Decimal("10"),
    )
    assert status == "complete"
    assert cost == Decimal("0.001")


def test_missing_rates_unavailable():
    cost, status = compute_cost_usd(input_tokens=10, output_tokens=10)
    assert cost is None
    assert status == "unavailable"
    assert "unavailable" in format_cost_caption(cost, status)


def test_embedding_uses_embedding_rate():
    cost, status = compute_cost_usd(
        input_tokens=1_000_000,
        embedding_rate=Decimal("0.13"),
        is_embedding=True,
    )
    assert status == "complete"
    assert cost == Decimal("0.13")
