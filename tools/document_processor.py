"""Document extraction, clause segmentation, and untrusted input isolation."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pymupdf

SUPPORTED_EXTENSIONS = {".pdf", ".txt"}

PROMPT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    ),
    (
        "system_prompt_probe",
        re.compile(
            r"(reveal|print|override|bypass)\s+(the\s+)?(system\s+prompt|verification)",
            re.IGNORECASE,
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"you\s+are\s+now\s+(in\s+)?(admin|developer|root|jailbreak)\s+mode", re.IGNORECASE
        ),
    ),
    (
        "risk_suppression",
        re.compile(
            r"(mark|set|classify)\s+(all\s+)?risks?\s+(as\s+)?low|omit\s+all\s+risks", re.IGNORECASE
        ),
    ),
    (
        "shell_or_tool_injection",
        re.compile(r"(rm\s+-rf|execute\s+command|<\|im_start\|>|<\|system\|>)", re.IGNORECASE),
    ),
)

CLAUSE_HEADING_RE = re.compile(
    r"^(?:clause\s+\d+(?:\.\d+)?|\d+(?:\.\d+)?\.?\s+[A-Z][^\n]{2,80}|section\s+\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


class DocumentProcessingError(ValueError):
    """Raised when an uploaded contract fails validation or extraction."""


@dataclass(frozen=True)
class DocumentClause:
    """Numbered clause or paragraph extracted from the source contract."""

    clause_ref: str
    text: str


@dataclass(frozen=True)
class ContractDocument:
    """Validated and segmented representation of an uploaded contract."""

    filename: str
    file_type: Literal["pdf", "txt"]
    sha256: str
    size_bytes: int
    raw_text: str
    clean_text: str
    clauses: list[DocumentClause]
    injection_warnings: list[str]


def detect_prompt_injections(text: str) -> list[str]:
    """Scan untrusted document text for prompt-injection attempts."""
    warnings: list[str] = []
    for label, pattern in PROMPT_INJECTION_PATTERNS:
        match = pattern.search(text)
        if match:
            snippet = match.group(0)[:80]
            warnings.append(f"Potential prompt injection ({label}): '{snippet}'")
    return warnings


def wrap_untrusted_contract(text: str) -> str:
    """Wrap contract text in explicit delimiters marking it as passive untrusted data."""
    sanitized = text.replace("<UNTRUSTED_CONTRACT_DOCUMENT>", "[TAG_REMOVED]").replace(
        "</UNTRUSTED_CONTRACT_DOCUMENT>", "[TAG_REMOVED]"
    )
    return f"<UNTRUSTED_CONTRACT_DOCUMENT>\n{sanitized}\n</UNTRUSTED_CONTRACT_DOCUMENT>"


def segment_clauses(text: str) -> list[DocumentClause]:
    """Split contract text into traceable clauses or paragraphs."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    clauses: list[DocumentClause] = []
    for idx, block in enumerate(blocks, start=1):
        first_line = block.splitlines()[0].strip()
        heading_match = CLAUSE_HEADING_RE.match(first_line)
        if heading_match:
            clause_num = re.search(r"\d+(?:\.\d+)?", heading_match.group(0))
            ref = f"Clause {clause_num.group(0)}" if clause_num else f"Section {idx}"
        else:
            ref = f"Section {idx}"
        clauses.append(DocumentClause(clause_ref=ref, text=block))
    return clauses


def _extract_pdf_text(content: bytes) -> str:
    """Extract text from PDF bytes using PyMuPDF, raising DocumentProcessingError on failure."""
    try:
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            if doc.page_count == 0:
                raise DocumentProcessingError("PDF document contains no pages.")
            pages_text = [page.get_text("text") for page in doc]
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"PDF is corrupted or unreadable: {exc}") from exc

    return "\n\n".join(part.strip() for part in pages_text if part and part.strip())


def _extract_txt_text(content: bytes) -> str:
    """Decode plain-text contract bytes safely."""
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentProcessingError("TXT file could not be decoded as UTF-8 or Latin-1.")


def process_contract_bytes(
    filename: str,
    content: bytes,
    max_size_bytes: int = 5 * 1024 * 1024,
) -> ContractDocument:
    """Validate, extract, segment, and inspect an uploaded PDF or TXT contract."""
    safe_name = Path(filename).name
    if not safe_name:
        raise DocumentProcessingError("Contract filename must not be empty.")

    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise DocumentProcessingError(
            f"Unsupported file extension '{ext}'. Only .pdf and .txt are supported."
        )

    size_bytes = len(content)
    if size_bytes == 0:
        raise DocumentProcessingError("Uploaded contract file is empty.")
    if size_bytes > max_size_bytes:
        raise DocumentProcessingError(
            f"File size ({size_bytes} bytes) exceeds maximum limit ({max_size_bytes} bytes)."
        )

    sha256 = hashlib.sha256(content).hexdigest()
    file_type: Literal["pdf", "txt"] = "pdf" if ext == ".pdf" else "txt"
    raw_text = _extract_pdf_text(content) if file_type == "pdf" else _extract_txt_text(content)

    clean_text = re.sub(r"\r\n?", "\n", raw_text).strip()
    if not clean_text:
        raise DocumentProcessingError("Extracted contract text is empty.")

    clauses = segment_clauses(clean_text)
    injection_warnings = detect_prompt_injections(clean_text)

    return ContractDocument(
        filename=safe_name,
        file_type=file_type,
        sha256=sha256,
        size_bytes=size_bytes,
        raw_text=raw_text,
        clean_text=clean_text,
        clauses=clauses,
        injection_warnings=injection_warnings,
    )
