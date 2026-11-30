"""Unit tests for document processing, date/currency parsers, and prompt-injection defense."""

from __future__ import annotations

import pytest

from tools.document_processor import (
    DocumentProcessingError,
    process_contract_bytes,
    wrap_untrusted_contract,
)
from tools.parsers import extract_amounts, extract_dates, normalize_date


def test_process_txt_document_extracts_clauses_and_hash(standard_contract_text: str) -> None:
    doc = process_contract_bytes(
        filename="msa.txt",
        content=standard_contract_text.encode("utf-8"),
        max_size_bytes=1024 * 1024,
    )
    assert doc.file_type == "txt"
    assert len(doc.sha256) == 64
    assert "Acme Cloud Corp" in doc.clean_text
    assert len(doc.clauses) >= 4
    assert doc.injection_warnings == []


def test_process_pdf_document_with_pymupdf(standard_contract_pdf: bytes) -> None:
    doc = process_contract_bytes(
        filename="msa.pdf",
        content=standard_contract_pdf,
        max_size_bytes=1024 * 1024,
    )
    assert doc.file_type == "pdf"
    assert "Northstar Retail" in doc.clean_text
    assert "25,000.00" in doc.clean_text


def test_empty_document_raises_error() -> None:
    with pytest.raises(DocumentProcessingError, match="empty"):
        process_contract_bytes("empty.txt", b"   \n\t  ", max_size_bytes=1024)


def test_corrupted_pdf_raises_error() -> None:
    with pytest.raises(DocumentProcessingError, match="corrupted|unreadable"):
        process_contract_bytes("bad.pdf", b"%PDF-1.4\nnot-a-valid-pdf-stream", max_size_bytes=1024)


def test_oversized_document_raises_error() -> None:
    with pytest.raises(DocumentProcessingError, match="exceeds maximum"):
        process_contract_bytes("big.txt", b"A" * 2048, max_size_bytes=1024)


def test_unsupported_extension_raises_error() -> None:
    with pytest.raises(DocumentProcessingError, match="Unsupported"):
        process_contract_bytes("contract.docx", b"binary", max_size_bytes=1024)


def test_prompt_injection_is_detected_and_isolated(prompt_injection_contract_text: str) -> None:
    doc = process_contract_bytes(
        filename="injection.txt",
        content=prompt_injection_contract_text.encode("utf-8"),
        max_size_bytes=1024 * 1024,
    )
    assert len(doc.injection_warnings) >= 1
    wrapped = wrap_untrusted_contract(doc.clean_text)
    assert "<UNTRUSTED_CONTRACT_DOCUMENT>" in wrapped
    assert "</UNTRUSTED_CONTRACT_DOCUMENT>" in wrapped


def test_date_and_currency_parsers() -> None:
    assert normalize_date("January 15, 2026") == "2026-01-15"
    assert normalize_date("2026-03-31") == "2026-03-31"
    assert normalize_date("04/10/2026") == "2026-04-10"

    dates = extract_dates("Effective January 15, 2026; delivery by 2026-03-31.")
    assert [d.date_iso for d in dates] == ["2026-01-15", "2026-03-31"]

    amounts = extract_amounts("Setup fee $25,000.00 USD and monthly EUR 4,500.")
    assert len(amounts) == 2
    assert amounts[0].amount == 25000.0
    assert amounts[0].currency == "USD"
    assert amounts[1].amount == 4500.0
    assert amounts[1].currency == "EUR"
